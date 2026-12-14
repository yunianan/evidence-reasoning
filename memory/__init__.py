"""第五层汇总与 Memory：跨诊疗周期的结构化记忆。

本包只做“周期总结、持久化、外部文档、下期 Prompt 输入”，不重新诊断、
不改变 L1 安全结论，也不把记忆内容写成患者证据。
"""

from memory.documents import EpisodeMemoryDocuments
from memory.prompt import build_memory_prompt
from memory.schemas import (
    EPISODE_SCHEMA_VERSION,
    EpisodeDiagnosis,
    EpisodeIntake,
    EpisodeMemoryRecord,
    EpisodeReview,
    EpisodeSafety,
    EpisodeScale,
    EpisodeSummary,
    EpisodeTrace,
    EpisodeTreatment,
    MemoryRecall,
)
from memory.service import EpisodeMemoryService
from memory.store import (
    MemoryConflictError,
    MemoryIntegrityError,
    MemoryStoreError,
    SqliteEpisodeMemoryStore,
)
from memory.summarizer import build_episode_summary

__all__ = [
    "EPISODE_SCHEMA_VERSION",
    "EpisodeDiagnosis",
    "EpisodeIntake",
    "EpisodeMemoryDocuments",
    "EpisodeMemoryRecord",
    "EpisodeMemoryService",
    "EpisodeReview",
    "EpisodeSafety",
    "EpisodeScale",
    "EpisodeSummary",
    "EpisodeTrace",
    "EpisodeTreatment",
    "MemoryConflictError",
    "MemoryIntegrityError",
    "MemoryRecall",
    "MemoryStoreError",
    "SqliteEpisodeMemoryStore",
    "build_episode_summary",
    "build_memory_prompt",
]
