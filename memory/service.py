"""第五层汇总与 Memory 的应用服务。

职责：
1. 新会话开始时按患者标识召回既往周期，生成下一期 Prompt 输入；
2. 会话结束时把整期汇总写入数据库，并同步到外部文档知识库；
3. 数据库与文档互为备份，任一侧可重建另一侧。
"""

from __future__ import annotations

import os
from threading import RLock
from typing import TYPE_CHECKING

from memory.documents import EpisodeMemoryDocuments
from memory.prompt import DEFAULT_MAX_CHARS, DEFAULT_MAX_EPISODES, build_memory_prompt
from memory.schemas import (
    EpisodeMemoryRecord,
    EpisodeSummary,
    MemoryRecall,
    TerminationReason,
)
from memory.store import (
    MemoryConflictError,
    SqliteEpisodeMemoryStore,
)
from memory.summarizer import build_episode_summary

if TYPE_CHECKING:  # pragma: no cover - 仅类型提示
    from orchestration.schemas import PipelineSession


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


class EpisodeMemoryService:
    """周期汇总、持久化与召回的统一入口。"""

    def __init__(
        self,
        *,
        store: SqliteEpisodeMemoryStore | None = None,
        documents: EpisodeMemoryDocuments | None = None,
        enabled: bool | None = None,
        max_episodes: int = DEFAULT_MAX_EPISODES,
        max_prompt_chars: int = DEFAULT_MAX_CHARS,
    ) -> None:
        self._store = store
        self._documents = documents
        self._lock = RLock()
        self.enabled = _env_flag("MEMORY_ENABLED", True) if enabled is None else enabled
        self.max_episodes = max_episodes
        self.max_prompt_chars = max_prompt_chars

    # ------------------------------------------------------------------ 后端
    @property
    def store(self) -> SqliteEpisodeMemoryStore:
        with self._lock:
            if self._store is None:
                self._store = SqliteEpisodeMemoryStore()
            return self._store

    @property
    def documents(self) -> EpisodeMemoryDocuments:
        with self._lock:
            if self._documents is None:
                self._documents = EpisodeMemoryDocuments()
            return self._documents

    @property
    def db_path(self) -> str | None:
        return str(self.store.db_path) if self.enabled else None

    @property
    def document_root(self) -> str | None:
        return str(self.documents.root) if self.enabled else None

    # ------------------------------------------------------------------ 查询
    def next_cycle_index(self, patient_ref: str) -> int:
        if not self.enabled:
            return 1
        return self.store.next_cycle_index(patient_ref)

    def get(self, episode_id: str) -> EpisodeSummary | None:
        if not self.enabled:
            return None
        return self.store.get(episode_id)

    def get_by_session(self, session_id: str) -> EpisodeSummary | None:
        if not self.enabled:
            return None
        return self.store.get_by_session(session_id)

    def latest(self, patient_ref: str) -> EpisodeSummary | None:
        if not self.enabled:
            return None
        return self.store.latest(patient_ref)

    def list_episodes(self, patient_ref: str, limit: int | None = None) -> list[EpisodeSummary]:
        if not self.enabled:
            return []
        return self.store.list_for_patient(patient_ref, limit=limit)

    def count(self, patient_ref: str | None = None) -> int:
        if not self.enabled:
            return 0
        return self.store.count(patient_ref)

    # ------------------------------------------------------------------ 召回
    def recall(self, patient_ref: str, *, max_episodes: int | None = None) -> MemoryRecall:
        """读取既往周期并构造下期 Prompt；任何失败都退化为“无记忆继续”。"""
        if not self.enabled or not patient_ref.strip():
            return MemoryRecall(patient_ref=patient_ref, source="none")

        limit = max_episodes or self.max_episodes
        episodes: list[EpisodeSummary] = []
        total = 0
        source = "none"
        degraded: list[str] = []

        try:
            episodes = self.store.list_for_patient(patient_ref, limit=limit)
            total = self.store.count(patient_ref)
            if episodes:
                source = "database"
        except Exception as exc:  # 数据库不可用时仍应能开始新周期
            degraded.append(f"database:{type(exc).__name__}")

        if not episodes:
            try:
                documented = self.documents.read_records(patient_ref)
                if documented:
                    self.documents.hydrate(self.store)
                    episodes = self.store.list_for_patient(patient_ref, limit=limit)
                    total = self.store.count(patient_ref)
                    source = "documents"
            except Exception as exc:
                degraded.append(f"documents:{type(exc).__name__}")

        prompt = build_memory_prompt(
            episodes, max_episodes=limit, max_chars=self.max_prompt_chars
        )
        return MemoryRecall(
            patient_ref=patient_ref,
            episodes=episodes,
            prompt=prompt,
            source=source,
            total_cycles=total,
            degraded_reason="；".join(degraded),
        )

    # ------------------------------------------------------------------ 汇总
    def record(
        self,
        session: "PipelineSession",
        *,
        termination: TerminationReason = "unknown",
        termination_detail: str = "",
        referral_messages: list[dict[str, str]] | None = None,
    ) -> EpisodeMemoryRecord | None:
        """把一期会话写成周期记忆；重复调用返回既有记录。"""
        if not self.enabled:
            return None
        patient_ref = str(getattr(session, "patient_ref", "") or "")
        if not patient_ref.strip():
            raise ValueError("会话缺少 patient_ref，无法写入 Memory")

        with self._lock:
            existing = self.store.get_by_session(session.session_id)
            if existing is not None:
                if referral_messages is not None:
                    self.store.save(
                        existing, referral_messages=referral_messages,
                        safety_passport=session.l1_passport,
                    )
                return self._record_for(existing, duplicate=True)

            # 同一浏览器可在多个标签页开启疗程，保存时重新核对周期编号。
            cycle_index = max(session.cycle_index, self.store.next_cycle_index(patient_ref))
            summary = build_episode_summary(
                session,
                patient_ref=patient_ref,
                cycle_index=cycle_index,
                termination=termination,
                termination_detail=termination_detail,
            )
            try:
                summary = self.store.save(
                    summary, referral_messages=referral_messages,
                    safety_passport=session.l1_passport,
                )
            except MemoryConflictError:
                found = self.store.get_by_session(session.session_id)
                if found is None:
                    raise
                if referral_messages is not None:
                    self.store.save(
                        found, referral_messages=referral_messages,
                        safety_passport=session.l1_passport,
                    )
                return self._record_for(found, duplicate=True)
            return self._record_for(summary, duplicate=False)

    def _record_for(self, summary: EpisodeSummary, *, duplicate: bool) -> EpisodeMemoryRecord:
        # 重试时也同步文档，补齐上次中途写入失败的 Markdown 或索引。
        documents = self.documents.write(summary)
        return EpisodeMemoryRecord(
            summary=summary,
            stored_in_database=True,
            document_paths=documents.paths(),
            index_path=str(documents.index),
            duplicate=duplicate,
        )

    # ------------------------------------------------------------------ 维护
    def hydrate_from_documents(self) -> int:
        if not self.enabled:
            return 0
        return self.documents.hydrate(self.store)

    def close(self) -> None:
        if self._store is not None:
            self._store.close()
