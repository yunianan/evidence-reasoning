"""Redis short-term memory for the HTTP conversation."""

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Event, Thread
from typing import Any
from uuid import uuid4

from redis import Redis
from redis.client import Pipeline
from redis.exceptions import LockNotOwnedError, RedisError, WatchError
from redis.lock import Lock

from orchestration.orchestrator import FiveLayerOrchestrator


Messages = tuple[tuple[str, str], ...]
SaveTurn = Callable[[Messages], None]
LEASE_SECONDS = 60


class SessionExpired(Exception):
    pass


class SessionBusy(Exception):
    pass


class RedisSessionMemory:
    def __init__(self, client: Redis, ttl_seconds: int = 1800) -> None:
        if ttl_seconds <= 0:
            raise ValueError("REDIS_SESSION_TTL_SECONDS 必须是正整数。")
        self.client = client
        self.ttl_seconds = ttl_seconds

    @classmethod
    def from_env(cls) -> "RedisSessionMemory | None":
        url = os.getenv("REDIS_URL", "").strip()
        if not url:
            return None
        try:
            ttl = int(os.getenv("REDIS_SESSION_TTL_SECONDS", "1800"))
            client = Redis.from_url(
                url, decode_responses=True, socket_connect_timeout=3, socket_timeout=5,
            )
        except ValueError:
            raise ValueError("请检查 REDIS_URL 和 REDIS_SESSION_TTL_SECONDS。") from None
        return cls(client, ttl)

    @staticmethod
    def _keys(session_id: str) -> tuple[str, str, str]:
        prefix = f"psychotherapy:session:{{{session_id}}}"
        return f"{prefix}:state", f"{prefix}:messages", f"{prefix}:lock"

    def _renew(self, batch: Pipeline, state_key: str, messages_key: str) -> None:
        batch.expire(state_key, self.ttl_seconds)
        batch.expire(messages_key, self.ttl_seconds)

    def _write(
        self,
        batch: Pipeline,
        state_key: str,
        messages_key: str,
        fields: dict[str, str],
        previous: dict[str, str],
        messages: Messages,
    ) -> None:
        changed = {key: value for key, value in fields.items() if previous.get(key) != value}
        removed = previous.keys() - fields.keys()
        if changed:
            batch.hset(state_key, mapping=changed)
        if removed:
            batch.hdel(state_key, *removed)
        if messages:
            entries = [
                json.dumps({"role": role, "text": text}, ensure_ascii=False)
                for role, text in messages
            ]
            batch.rpush(messages_key, *entries)
        self._renew(batch, state_key, messages_key)
        batch.execute()

    def start(
        self, orchestrator: FiveLayerOrchestrator, session_id: str, greeting: str,
    ) -> None:
        state_key, messages_key, _ = self._keys(session_id)
        fields = orchestrator.export_session_state(session_id)
        with self.client.pipeline() as batch:
            self._write(batch, state_key, messages_key, fields, {}, (("system", greeting),))

    @contextmanager
    def _hold_lock(self, lock_key: str) -> Iterator[tuple[str, Callable[[], None]]]:
        lock = self.client.lock(lock_key, timeout=LEASE_SECONDS, thread_local=False)
        token = uuid4().hex
        if not lock.acquire(blocking=False, token=token):
            raise SessionBusy
        stop = Event()
        heartbeat = Thread(target=self._renew_lock, args=(lock, stop), daemon=True)
        heartbeat.start()

        def stop_heartbeat() -> None:
            stop.set()
            heartbeat.join()

        try:
            yield token, stop_heartbeat
        finally:
            stop_heartbeat()
            try:
                lock.release()
            except RedisError:
                # The lease expires even when the worker cannot release it.
                pass

    @staticmethod
    def _renew_lock(lock: Lock, stop: Event) -> None:
        while not stop.wait(LEASE_SECONDS / 4):
            try:
                lock.extend(LEASE_SECONDS, replace_ttl=True)
            except LockNotOwnedError:
                return
            except RedisError:
                continue

    @contextmanager
    def turn(
        self, orchestrator: FiveLayerOrchestrator, session_id: str, *, patient_ref: str | None = None,
    ) -> Iterator[SaveTurn]:
        state_key, messages_key, lock_key = self._keys(session_id)
        try:
            with self._hold_lock(lock_key) as (token, stop_heartbeat):
                with self.client.pipeline() as batch:
                    batch.watch(state_key, messages_key)
                    previous = batch.hgetall(state_key)
                    if (
                        not previous
                        or (patient_ref is not None and previous.get("patient_ref") != patient_ref)
                        or not batch.exists(messages_key)
                    ):
                        raise SessionExpired
                    if "conversation" not in previous:
                        previous["conversation"] = json.dumps([
                            json.loads(entry)
                            for entry in batch.lrange(messages_key, 0, -1)
                        ], ensure_ascii=False)
                    batch.multi()
                    self._renew(batch, state_key, messages_key)
                    batch.execute()

                def save(messages: Messages) -> None:
                    fields = orchestrator.export_session_state(session_id)
                    stop_heartbeat()
                    with self.client.pipeline() as batch:
                        batch.watch(lock_key, state_key, messages_key)
                        if batch.get(lock_key) != token:
                            raise SessionBusy
                        if batch.exists(state_key, messages_key) != 2:
                            raise SessionExpired
                        batch.multi()
                        self._write(batch, state_key, messages_key, fields, previous, messages)

                try:
                    orchestrator.import_session_state(previous)
                    yield save
                finally:
                    orchestrator.release_session(session_id)
        except WatchError:
            raise SessionBusy from None

    def recent(self, session_id: str, patient_ref: str, limit: int) -> list[dict[str, Any]]:
        state_key, messages_key, _ = self._keys(session_id)
        with self.client.pipeline() as batch:
            batch.hget(state_key, "patient_ref")
            batch.lrange(messages_key, -limit, -1)
            owner, entries = batch.execute()
        if owner != patient_ref or not entries:
            raise SessionExpired
        return [json.loads(entry) for entry in entries]
