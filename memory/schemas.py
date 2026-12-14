"""跨周期 Memory 的稳定数据结构。

`EpisodeSummary` 是一个诊疗周期（一次会话）的汇总契约：它是第五层写给未来
诊疗周期的“记忆”，因此每条记录都带版本号、校验和和可追溯引用。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EPISODE_SCHEMA_VERSION = "1.0"

TerminationReason = Literal[
    "completed",
    "patient_exit",
    "manual_review",
    "safety_stop",
    "model_error",
    "aborted",
    "unknown",
]
MemorySource = Literal["database", "documents", "mixed", "none"]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class EpisodeSafety(BaseModel):
    """一个周期内 L1 的安全轨迹摘要。"""

    model_config = ConfigDict(extra="forbid")

    max_risk_level: int = Field(default=1, ge=0, le=3)
    crisis_seen: bool = False
    safety_flags: list[str] = Field(default_factory=list)
    sensitive_topics: list[str] = Field(default_factory=list)
    decision_paths: list[str] = Field(default_factory=list)
    message_ids: list[str] = Field(default_factory=list)


class EpisodeScale(BaseModel):
    """已完成量表的结构化结果；只保留分数和分级，不重复逐题答案。"""

    model_config = ConfigDict(extra="forbid")

    scale_name: str
    status: str = "completed"
    score: int | None = None
    threshold: str | None = None


class EpisodeIntake(BaseModel):
    """L2 患者画像的浓缩版本，保留足以续接访谈的字段。"""

    model_config = ConfigDict(extra="forbid")

    chief_complaints: list[str] = Field(default_factory=list)
    emotions: list[str] = Field(default_factory=list)
    duration_days: int | None = None
    functional_impairment: bool | None = None
    patient_goals: list[str] = Field(default_factory=list)
    motivation: dict[str, Any] = Field(default_factory=dict)
    scales: list[EpisodeScale] = Field(default_factory=list)
    information_sufficiency: str = ""
    confirmation: str = ""
    missing_dimensions: list[str] = Field(default_factory=list)
    evidence_count: int = 0


class EpisodeDiagnosis(BaseModel):
    """L3 已复核诊断与疗法选择的浓缩版本。"""

    model_config = ConfigDict(extra="forbid")

    primary_code: str = ""
    primary_label: str = ""
    comorbidities: list[str] = Field(default_factory=list)
    therapy_type: str = ""
    plugins: list[str] = Field(default_factory=list)
    severity_level: int | None = None
    verifier_routing: str = ""
    candidate_confidence: float | None = None


class EpisodeTreatment(BaseModel):
    """L4 实际执行的治疗轮次摘要。"""

    model_config = ConfigDict(extra="forbid")

    started: bool = False
    turns: int = 0
    techniques: list[str] = Field(default_factory=list)
    goals: list[str] = Field(default_factory=list)
    fallback_turns: int = 0
    manual_review_turns: int = 0


class EpisodeReview(BaseModel):
    """L4 回复审核在本疗程内的统计。"""

    model_config = ConfigDict(extra="forbid")

    reviewed_turns: int = 0
    passed_turns: int = 0
    fallback_used: bool = False
    last_fail_reasons: list[str] = Field(default_factory=list)


class EpisodeTrace(BaseModel):
    """可追溯性引用：把汇总指回原始会话、消息、证据和报告哈希。"""

    model_config = ConfigDict(extra="forbid")

    l2_session_id: str | None = None
    l4_session_id: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    report_hash: str = ""
    internal_flags: list[str] = Field(default_factory=list)


class EpisodeSummary(BaseModel):
    """一个完整诊疗周期的第五层汇总，也是下一期的 Memory 输入。"""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = EPISODE_SCHEMA_VERSION
    episode_id: str = Field(min_length=1)
    patient_ref: str = Field(min_length=1)
    cycle_index: int = Field(ge=1)
    session_id: str = Field(min_length=1)
    started_at: str
    ended_at: str
    termination: TerminationReason = "unknown"
    termination_detail: str = ""
    final_route: str = ""
    safety: EpisodeSafety = Field(default_factory=EpisodeSafety)
    intake: EpisodeIntake = Field(default_factory=EpisodeIntake)
    diagnosis: EpisodeDiagnosis | None = None
    treatment: EpisodeTreatment = Field(default_factory=EpisodeTreatment)
    review: EpisodeReview = Field(default_factory=EpisodeReview)
    narrative: str = ""
    key_facts: list[str] = Field(default_factory=list)
    open_issues: list[str] = Field(default_factory=list)
    next_session_prompt: str = ""
    trace: EpisodeTrace = Field(default_factory=EpisodeTrace)
    created_at: str = Field(default_factory=utc_now)
    checksum: str = ""

    def payload(self) -> dict[str, Any]:
        """参与校验和计算的字段集合（不含 checksum 自身）。"""
        data = self.model_dump(mode="json")
        data.pop("checksum", None)
        return data

    def compute_checksum(self) -> str:
        encoded = json.dumps(
            self.payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def sealed(self) -> "EpisodeSummary":
        """返回带校验和的不可变副本；已封存且内容一致时原样返回。"""
        digest = self.compute_checksum()
        if self.checksum == digest:
            return self
        if self.checksum and self.checksum != digest:
            raise ValueError("EpisodeSummary 校验和与内容不一致")
        return self.model_copy(update={"checksum": digest})

    def verify_checksum(self) -> bool:
        return bool(self.checksum) and self.checksum == self.compute_checksum()

    def scale_line(self) -> str:
        parts = [
            f"{item.scale_name}={item.score}" + (f"（{item.threshold}）" if item.threshold else "")
            for item in self.intake.scales
            if item.score is not None
        ]
        return "；".join(parts)


class MemoryRecall(BaseModel):
    """一次记忆召回结果：结构化记录 + 可直接嵌入下期 Prompt 的文本块。"""

    model_config = ConfigDict(extra="forbid")

    patient_ref: str
    episodes: list[EpisodeSummary] = Field(default_factory=list)
    prompt: str = ""
    source: MemorySource = "none"
    total_cycles: int = 0
    degraded_reason: str = ""

    @property
    def cycles(self) -> int:
        return len(self.episodes)

    def to_l2_context(self) -> dict[str, Any]:
        """给 L2 Prompt 的只读上下文；不包含任何可写入证据的字段。"""
        if not self.episodes:
            return {}
        return {
            "recall_source": self.source,
            "total_prior_cycles": self.total_cycles,
            "prior_cycles": [episode_entry(item) for item in self.episodes],
            "prompt_block": self.prompt,
            "usage_note": (
                "既往周期记录只用于保持连续性和核对变化，不是本轮患者事实；"
                "不得写入证据节点，不得覆盖 L1 安全结论，冲突时以本轮患者原话为准。"
            ),
        }


def episode_entry(summary: EpisodeSummary) -> dict[str, Any]:
    """Prompt 中单条记忆的精简结构（有界、无原始对话文本）。"""
    diagnosis = summary.diagnosis
    return {
        "cycle_index": summary.cycle_index,
        "ended_at": summary.ended_at,
        "termination": summary.termination,
        "complaints": summary.intake.chief_complaints[:6],
        "scales": summary.scale_line(),
        "diagnosis": (
            f"{diagnosis.primary_label}（{diagnosis.primary_code}）"
            if diagnosis and diagnosis.primary_code
            else (diagnosis.primary_label if diagnosis else "")
        ),
        "therapy": diagnosis.therapy_type if diagnosis else "",
        "treatment_turns": summary.treatment.turns,
        "open_issues": summary.open_issues[:4],
        "summary": summary.narrative[:160],
    }


class EpisodeMemoryRecord(BaseModel):
    """一次写入的结果回执：数据库记录 + 外部文档路径。"""

    model_config = ConfigDict(extra="forbid")

    summary: EpisodeSummary
    stored_in_database: bool = False
    document_paths: list[str] = Field(default_factory=list)
    index_path: str = ""
    duplicate: bool = False
