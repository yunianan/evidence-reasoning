"""跨周期 Memory 的数据库存储。

默认使用 SQLite（单文件、零运维、可审计），表结构刻意保持简单：
- `episode_memory`：一期诊疗周期一行，保存完整 JSON 摘要和校验和；
- `episode_memory_audit`：写入、删除等事件，便于追溯；
- `memory_meta`：Schema 版本等元信息。

后续要把同一契约换到 PostgreSQL/MySQL 时，只需要替换本模块的实现，
上层 service 与 Prompt 渲染无需改动。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

from memory.schemas import EPISODE_SCHEMA_VERSION, EpisodeSummary, utc_now

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_RELATIVE = Path("artifacts") / "memory" / "episode_memory.sqlite3"


class MemoryStoreError(RuntimeError):
    """Memory 存储层错误基类。"""


class MemoryConflictError(MemoryStoreError):
    """同一患者同一周期或同一 episode 已存在且内容不同。"""


class MemoryIntegrityError(MemoryStoreError):
    """校验和不匹配或记录损坏。"""


def default_db_path() -> Path:
    raw = (os.getenv("MEMORY_DB_PATH") or "").strip()
    if raw:
        path = Path(raw).expanduser()
        return path if path.is_absolute() else (Path.cwd() / path)
    return PROJECT_ROOT / DEFAULT_DB_RELATIVE


class SqliteEpisodeMemoryStore:
    """SQLite 实现的周期记忆库。"""

    _SCHEMA = (
        """
        CREATE TABLE IF NOT EXISTS episode_memory (
            episode_id TEXT PRIMARY KEY,
            schema_version TEXT NOT NULL,
            patient_ref TEXT NOT NULL,
            session_id TEXT NOT NULL,
            cycle_index INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT NOT NULL,
            termination TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            summary_text TEXT NOT NULL,
            checksum TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_episode_memory_patient_cycle
        ON episode_memory(patient_ref, cycle_index)
        """,
        """
        CREATE INDEX IF NOT EXISTS ix_episode_memory_patient_ended
        ON episode_memory(patient_ref, ended_at DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS ix_episode_memory_session
        ON episode_memory(session_id)
        """,
        """
        CREATE TABLE IF NOT EXISTS episode_memory_audit (
            audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            patient_ref TEXT NOT NULL,
            episode_id TEXT,
            detail TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS memory_meta (
            meta_key TEXT PRIMARY KEY,
            meta_value TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS safety_referrals (
            session_id TEXT PRIMARY KEY,
            episode_id TEXT NOT NULL UNIQUE
                REFERENCES episode_memory(episode_id) ON DELETE CASCADE,
            recorded_at TEXT NOT NULL,
            transcript_json TEXT NOT NULL,
            safety_passport_json TEXT NOT NULL
        )
        """,
    )

    def __init__(self, db_path: str | Path | None = None, *, timeout: float = 10.0) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self.db_path = self.db_path.expanduser()
        self._lock = threading.RLock()
        self._timeout = timeout
        self._conn: sqlite3.Connection | None = None
        self._open()

    # ------------------------------------------------------------------ 连接
    @property
    def is_memory(self) -> bool:
        return str(self.db_path) == ":memory:"

    def _open(self) -> None:
        if not self.is_memory:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path), timeout=self._timeout, check_same_thread=False
        )
        conn.row_factory = sqlite3.Row
        if not self.is_memory:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        self._conn = conn
        self.initialize()

    def initialize(self) -> None:
        with self._lock:
            conn = self._connection()
            for statement in self._SCHEMA:
                conn.execute(statement)
            conn.execute(
                "INSERT OR REPLACE INTO memory_meta(meta_key, meta_value) VALUES(?, ?)",
                ("schema_version", EPISODE_SCHEMA_VERSION),
            )
            conn.commit()

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            raise MemoryStoreError("Memory 数据库连接已关闭")
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __enter__(self) -> "SqliteEpisodeMemoryStore":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ------------------------------------------------------------------ 写入
    def save(
        self, summary: EpisodeSummary, *,
        referral_messages: list[dict[str, str]] | None = None,
        safety_passport: dict[str, Any] | None = None,
    ) -> EpisodeSummary:
        """保存一条周期记忆；记录不可被静默覆盖。"""
        sealed = summary if summary.verify_checksum() else summary.sealed()
        payload = sealed.model_dump(mode="json")
        now = utc_now()
        with self._lock:
            conn = self._connection()
            try:
                existing = conn.execute(
                    "SELECT episode_id, checksum FROM episode_memory"
                    " WHERE patient_ref = ? AND cycle_index = ?",
                    (sealed.patient_ref, sealed.cycle_index),
                ).fetchone()
                if existing is not None and existing["episode_id"] != sealed.episode_id:
                    raise MemoryConflictError(
                        f"患者 {sealed.patient_ref} 的第 {sealed.cycle_index} 期已有记忆记录"
                    )
                same = conn.execute(
                    "SELECT checksum FROM episode_memory WHERE episode_id = ?",
                    (sealed.episode_id,),
                ).fetchone()
                if same is not None and same["checksum"] != sealed.checksum:
                    raise MemoryConflictError(
                        f"记忆记录 {sealed.episode_id} 已存在且内容不同，拒绝覆盖"
                    )
                conn.execute(
                    """
                    INSERT INTO episode_memory (
                        episode_id, schema_version, patient_ref, session_id,
                        cycle_index, started_at, ended_at, termination,
                        summary_json, summary_text, checksum, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(episode_id) DO UPDATE SET
                        summary_json = excluded.summary_json,
                        summary_text = excluded.summary_text,
                        checksum = excluded.checksum,
                        updated_at = excluded.updated_at
                    """,
                    (
                        sealed.episode_id,
                        sealed.schema_version,
                        sealed.patient_ref,
                        sealed.session_id,
                        sealed.cycle_index,
                        sealed.started_at,
                        sealed.ended_at,
                        sealed.termination,
                        json.dumps(payload, ensure_ascii=False),
                        sealed.narrative,
                        sealed.checksum,
                        sealed.created_at,
                        now,
                    ),
                )
                if referral_messages is not None:
                    conn.execute(
                        """
                        INSERT INTO safety_referrals (
                            session_id, episode_id, recorded_at,
                            transcript_json, safety_passport_json
                        ) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(session_id) DO NOTHING
                        """,
                        (
                            sealed.session_id, sealed.episode_id, now,
                            json.dumps(referral_messages, ensure_ascii=False),
                            json.dumps(safety_passport or {}, ensure_ascii=False),
                        ),
                    )
                conn.execute(
                    "INSERT INTO episode_memory_audit"
                    " (event_type, patient_ref, episode_id, detail, created_at)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (
                        "saved",
                        sealed.patient_ref,
                        sealed.episode_id,
                        f"cycle={sealed.cycle_index};session={sealed.session_id}",
                        now,
                    ),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return sealed

    # ------------------------------------------------------------------ 读取
    def get_referral(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection().execute(
                """
                SELECT r.*, e.patient_ref, e.termination, e.summary_json
                FROM safety_referrals r
                JOIN episode_memory e ON e.episode_id = r.episode_id
                WHERE r.session_id = ?
                """,
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["messages"] = json.loads(result.pop("transcript_json"))
        result["safety_passport"] = json.loads(result.pop("safety_passport_json"))
        result["termination_detail"] = json.loads(result.pop("summary_json"))["termination_detail"]
        return result

    def get(self, episode_id: str) -> EpisodeSummary | None:
        with self._lock:
            row = self._connection().execute(
                "SELECT summary_json, checksum FROM episode_memory WHERE episode_id = ?",
                (episode_id,),
            ).fetchone()
        return self._decode(row) if row is not None else None

    def get_by_session(self, session_id: str) -> EpisodeSummary | None:
        with self._lock:
            row = self._connection().execute(
                "SELECT summary_json, checksum FROM episode_memory"
                " WHERE session_id = ? ORDER BY cycle_index DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return self._decode(row) if row is not None else None

    def get_by_cycle(self, patient_ref: str, cycle_index: int) -> EpisodeSummary | None:
        with self._lock:
            row = self._connection().execute(
                "SELECT summary_json, checksum FROM episode_memory"
                " WHERE patient_ref = ? AND cycle_index = ?",
                (patient_ref, cycle_index),
            ).fetchone()
        return self._decode(row) if row is not None else None

    def latest(self, patient_ref: str) -> EpisodeSummary | None:
        with self._lock:
            row = self._connection().execute(
                "SELECT summary_json, checksum FROM episode_memory"
                " WHERE patient_ref = ? ORDER BY cycle_index DESC LIMIT 1",
                (patient_ref,),
            ).fetchone()
        return self._decode(row) if row is not None else None

    def list_for_patient(self, patient_ref: str, limit: int | None = None) -> list[EpisodeSummary]:
        """按周期升序返回；`limit` 取最近的若干期。"""
        if limit is not None and limit < 1:
            raise ValueError("limit 必须大于 0")
        with self._lock:
            rows = self._connection().execute(
                "SELECT summary_json, checksum FROM episode_memory"
                " WHERE patient_ref = ? ORDER BY cycle_index DESC",
                (patient_ref,),
            ).fetchall()
        episodes = [self._decode(row) for row in rows]
        episodes = [item for item in episodes if item is not None]
        if limit is not None:
            episodes = episodes[:limit]
        return list(reversed(episodes))

    def next_cycle_index(self, patient_ref: str) -> int:
        with self._lock:
            row = self._connection().execute(
                "SELECT MAX(cycle_index) AS latest FROM episode_memory WHERE patient_ref = ?",
                (patient_ref,),
            ).fetchone()
        value = row["latest"] if row is not None else None
        return int(value or 0) + 1

    def count(self, patient_ref: str | None = None) -> int:
        with self._lock:
            if patient_ref is None:
                row = self._connection().execute(
                    "SELECT COUNT(*) AS total FROM episode_memory"
                ).fetchone()
            else:
                row = self._connection().execute(
                    "SELECT COUNT(*) AS total FROM episode_memory WHERE patient_ref = ?",
                    (patient_ref,),
                ).fetchone()
        return int(row["total"])

    def patients(self) -> list[str]:
        with self._lock:
            rows = self._connection().execute(
                "SELECT DISTINCT patient_ref FROM episode_memory ORDER BY patient_ref"
            ).fetchall()
        return [str(row["patient_ref"]) for row in rows]

    def audit_trail(self, patient_ref: str, limit: int = 50) -> list[dict[str, str]]:
        with self._lock:
            rows = self._connection().execute(
                "SELECT event_type, episode_id, detail, created_at FROM episode_memory_audit"
                " WHERE patient_ref = ? ORDER BY audit_id DESC LIMIT ?",
                (patient_ref, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ 删除
    def delete_patient(self, patient_ref: str) -> int:
        """按患者删除全部记忆（数据主体删除请求）。"""
        with self._lock:
            conn = self._connection()
            try:
                total = self.count(patient_ref)
                conn.execute("DELETE FROM episode_memory WHERE patient_ref = ?", (patient_ref,))
                conn.execute(
                    "INSERT INTO episode_memory_audit"
                    " (event_type, patient_ref, episode_id, detail, created_at)"
                    " VALUES (?, ?, ?, ?, ?)",
                    ("deleted_patient", patient_ref, None, f"records={total}", utc_now()),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return total

    # ------------------------------------------------------------------ 内部
    @staticmethod
    def _decode(row: sqlite3.Row | None) -> EpisodeSummary | None:
        if row is None:
            return None
        try:
            summary = EpisodeSummary.model_validate_json(row["summary_json"])
        except Exception as exc:  # pragma: no cover - 取决于磁盘损坏
            raise MemoryIntegrityError("记忆记录无法解析") from exc
        if not summary.verify_checksum():
            raise MemoryIntegrityError(
                f"记忆记录 {summary.episode_id} 校验和不匹配，可能已被篡改或损坏"
            )
        if summary.checksum != row["checksum"]:
            raise MemoryIntegrityError(
                f"记忆记录 {summary.episode_id} 与索引中的校验和不一致"
            )
        return summary
