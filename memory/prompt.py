"""把周期汇总渲染为下一期诊疗可用的 Prompt 输入。

这里的文本会被放进 L2 访谈模型的只读上下文，因此必须做到：
有界长度、明确标注“不是本轮患者事实”、不含原始对话原文和内部编号。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from memory.schemas import EpisodeSummary

TERMINATION_LABELS = {
    "completed": "本次周期完成",
    "patient_exit": "患者结束本次会话",
    "manual_review": "转入人工复核",
    "safety_stop": "安全流程终止",
    "model_error": "模型不可用而终止",
    "aborted": "流程提前终止",
    "unknown": "未记录结束原因",
}

MEMORY_PROMPT_HEADER = (
    "【跨周期诊疗记忆｜只读参考】\n"
    "以下是既往诊疗周期的结构化记录，仅用于保持连续性、避免重复询问，并温和核对变化。"
    "它们不是本轮患者事实，不得写入证据节点，也不得覆盖 L1 安全结论或本轮患者原话；"
    "如果与本轮陈述冲突，以本轮患者原话为准。不要向患者复述记录编号或量表分数细节。"
)

MEMORY_PROMPT_FOOTER = (
    "使用要求：只把这些记录当作背景；需要引用时先以本轮提问请患者重新确认，"
    "确认后再由 L2 证据规则写入患者画像。"
)

DEFAULT_MAX_EPISODES = 3
DEFAULT_MAX_CHARS = 1800


def _date(value: str) -> str:
    return (value or "")[:10]


def _shorten(value: str, limit: int) -> str:
    text = " ".join(value.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def episode_line(summary: EpisodeSummary) -> str:
    """单期记忆的一行摘要（有界、无原始对话）。"""
    parts: list[str] = []
    complaints = "、".join(summary.intake.chief_complaints[:5])
    if complaints:
        parts.append(f"主诉 {complaints}")
    scales = summary.scale_line()
    if scales:
        parts.append(f"量表 {scales}")

    diagnosis = summary.diagnosis
    if diagnosis is not None:
        label = diagnosis.primary_label.strip()
        code = diagnosis.primary_code.strip()
        if label or code:
            parts.append("初步诊断 " + (f"{code} {label}".strip() or "未记录"))
        if diagnosis.therapy_type:
            therapy = diagnosis.therapy_type
            if diagnosis.plugins:
                therapy += "＋" + "、".join(diagnosis.plugins[:3])
            parts.append(f"疗法 {therapy}")
        if diagnosis.severity_level:
            parts.append(f"严重度 {diagnosis.severity_level} 级")

    if summary.treatment.turns:
        parts.append(f"治疗 {summary.treatment.turns} 轮")
    if summary.treatment.fallback_turns:
        parts.append(f"其中 {summary.treatment.fallback_turns} 轮审核未过")
    if summary.intake.patient_goals:
        parts.append("目标 " + "、".join(summary.intake.patient_goals[:2]))
    if summary.open_issues:
        parts.append("未结事项 " + "、".join(summary.open_issues[:2]))
    if summary.intake.functional_impairment is not None:
        parts.append("功能受损 " + ("是" if summary.intake.functional_impairment else "否"))
    if summary.safety.max_risk_level >= 2 or summary.safety.crisis_seen:
        parts.append(f"L1 风险等级 {summary.safety.max_risk_level}")

    label = TERMINATION_LABELS.get(summary.termination, summary.termination)
    head = f"第{summary.cycle_index}期（{_date(summary.ended_at)} 结束，{label}）"
    body = "；".join(parts)
    line = f"{head}：{body}" if body else f"{head}：无结构化摘要"
    return _shorten(line, 320)


def build_memory_prompt(
    episodes: Sequence[EpisodeSummary] | Iterable[EpisodeSummary],
    *,
    max_episodes: int = DEFAULT_MAX_EPISODES,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> str:
    """构造下期 Prompt 的记忆块；没有历史时返回空字符串。"""
    ordered = sorted(list(episodes), key=lambda item: item.cycle_index)
    if max_episodes < 1:
        raise ValueError("max_episodes 必须大于 0")
    if max_chars < 400:
        raise ValueError("max_chars 过小，至少 400")
    if not ordered:
        return ""

    selected = ordered[-max_episodes:]
    omitted = len(ordered) - len(selected)
    lines = [episode_line(item) for item in selected]

    def assemble() -> str:
        chunks = [MEMORY_PROMPT_HEADER]
        if omitted:
            chunks.append(f"（更早的 {omitted} 期记录已省略，可在记忆库中按患者标识查询。）")
        chunks.extend(f"- {line}" for line in lines)
        chunks.append(MEMORY_PROMPT_FOOTER)
        return "\n".join(chunks)

    while len(lines) > 1 and len(assemble()) > max_chars:
        lines.pop(0)
        omitted += 1

    text = assemble()
    if len(text) <= max_chars:
        return text

    # 连一期完整记录都放不下：保留标题、截断说明和最新一期的片段。
    note = "（历史较长，已截断；完整记录见记忆库。）"
    budget = (
        max_chars
        - len(MEMORY_PROMPT_HEADER)
        - len(MEMORY_PROMPT_FOOTER)
        - len(note)
        - 8
    )
    if budget <= 0:
        return MEMORY_PROMPT_HEADER
    return "\n".join([
        MEMORY_PROMPT_HEADER,
        note,
        _shorten(episode_line(ordered[-1]), budget),
        MEMORY_PROMPT_FOOTER,
    ])
