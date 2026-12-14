"""从顶层会话生成第五层的周期汇总。

只读取编排层已经确认过的状态（L1 通行证、L2 画像、L3 报告、L4 治疗与审核记录），
不重新调用任何模型，因此汇总是确定性、可回溯的。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import TYPE_CHECKING, Any

from memory.prompt import TERMINATION_LABELS, build_memory_prompt
from memory.schemas import (
    EpisodeDiagnosis,
    EpisodeIntake,
    EpisodeReview,
    EpisodeSafety,
    EpisodeScale,
    EpisodeSummary,
    EpisodeTrace,
    EpisodeTreatment,
    TerminationReason,
    utc_now,
)

if TYPE_CHECKING:  # pragma: no cover - 仅用于类型提示，避免包级循环导入
    from orchestration.schemas import PipelineSession


def _value(obj: Any, name: str, default: Any = None) -> Any:
    return getattr(obj, name, default) if obj is not None else default


def _dedupe(items: list[str], limit: int | None = None) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = str(item).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
        if limit is not None and len(result) >= limit:
            break
    return result


_SYMPTOM_LABELS: dict[str, str] | None = None


def _symptom_label(code: str) -> str:
    """把 L2 的症状标识转成患者可读的中文标签。"""
    global _SYMPTOM_LABELS
    if _SYMPTOM_LABELS is None:
        try:
            from layers.layer2.symptom_vocabulary import ICD10_SYMPTOM_TERMS

            _SYMPTOM_LABELS = {
                key: value[0] for key, value in ICD10_SYMPTOM_TERMS.items()
            }
        except Exception:  # 词表不可用时退回原始标识
            _SYMPTOM_LABELS = {}
    return _SYMPTOM_LABELS.get(code, code)


def _safety(session: Any) -> EpisodeSafety:
    events = list(_value(session, "safety_events", []) or [])
    passport = _value(session, "l1_passport") or {}
    if not events and passport:
        events = [passport]

    max_risk = 0
    crisis = False
    flags: list[str] = []
    topics: list[str] = []
    paths: list[str] = []
    message_ids: list[str] = []
    for event in events:
        try:
            max_risk = max(max_risk, int(event.get("risk_level") or 0))
        except (TypeError, ValueError):
            pass
        crisis = crisis or bool(event.get("crisis_flag"))
        flags.extend(str(item) for item in event.get("flags") or [])
        topics.extend(str(item) for item in event.get("sensitive_topics") or [])
        path = str(event.get("decision_path") or "").strip()
        if path:
            paths.append(path)
        message_id = str(event.get("message_id") or "").strip()
        if message_id:
            message_ids.append(message_id)

    return EpisodeSafety(
        max_risk_level=min(max_risk or 1, 3),
        crisis_seen=crisis,
        safety_flags=_dedupe(flags, 12),
        sensitive_topics=_dedupe(topics, 12),
        decision_paths=_dedupe(paths, 8),
        message_ids=_dedupe(message_ids, 50),
    )


def _intake(intake: Any) -> EpisodeIntake:
    if intake is None:
        return EpisodeIntake()
    symptoms = [
        _symptom_label(getattr(item, "symptom", ""))
        for item in _value(intake, "key_symptoms_extracted", []) or []
    ]
    emotions = [getattr(item, "value", "") for item in _value(intake, "emotions", []) or []]
    context = _value(intake, "diagnostic_context")
    scales: list[EpisodeScale] = []
    for name, result in (intake.scale_results or {}).items():
        status = str(getattr(result, "status", ""))
        if status not in {"completed", "declined", "skipped"}:
            continue
        scales.append(
            EpisodeScale(
                scale_name=str(name),
                status=status,
                score=getattr(result, "score", None),
                threshold=getattr(result, "threshold", None),
            )
        )
    motivation = _value(intake, "motivation")
    return EpisodeIntake(
        chief_complaints=_dedupe(symptoms, 8),
        emotions=_dedupe(emotions, 6),
        duration_days=getattr(context, "symptom_duration_days", None),
        functional_impairment=getattr(context, "functional_impairment", None),
        patient_goals=_dedupe([str(item) for item in _value(intake, "patient_goals", []) or []], 6),
        motivation=motivation.model_dump(mode="json") if hasattr(motivation, "model_dump") else {},
        scales=scales,
        information_sufficiency=str(_value(intake, "information_sufficiency", "")),
        confirmation=str(_value(intake, "patient_confirmation", "")),
        missing_dimensions=_dedupe(
            [str(item) for item in _value(intake, "missing_dimensions", []) or []], 8
        ),
        evidence_count=len(_value(intake, "evidence_nodes", []) or []),
    )


def _diagnosis(report: Any, treatment_plan: Any = None) -> EpisodeDiagnosis | None:
    if report is None:
        return None
    review = _value(report, "icd10_review")
    primary = _value(_value(report, "diagnosis"), "primary")
    secondary = _value(_value(report, "diagnosis"), "secondary", []) or []
    therapy = treatment_plan or _value(report, "recommended_therapy")
    anchor = None
    if treatment_plan is None:
        try:
            anchor = report.to_anchor()
        except Exception:
            anchor = None

    code = str(getattr(review, "primary_code", "") or getattr(primary, "disorder", "") or "")
    label = str(
        getattr(primary, "label", "")
        or getattr(primary, "display_name", "")
        or getattr(primary, "name", "")
        or ""
    )
    therapy_type = str(
        getattr(therapy, "primary", "")
        or getattr(anchor, "therapy_type", "")
        or ""
    )
    plugins = [str(item) for item in (getattr(anchor, "plugins", None) or getattr(therapy, "addon", []) or [])]
    if not any((code, label, therapy_type, plugins)):
        return None
    return EpisodeDiagnosis(
        primary_code=code,
        primary_label=label,
        comorbidities=_dedupe([str(getattr(item, "disorder", "") or getattr(item, "label", "")) for item in secondary], 6),
        therapy_type=therapy_type,
        plugins=_dedupe(plugins, 6),
        severity_level=_value(report, "severity_level"),
        verifier_routing=str(_value(report, "verifier_routing", "")),
        candidate_confidence=_value(report, "candidate_confidence"),
    )


def _treatment(turns: list[dict[str, Any]]) -> EpisodeTreatment:
    techniques: list[str] = []
    goals: list[str] = []
    fallback = 0
    manual = 0
    for turn in turns:
        techniques.extend(str(turn.get("technique") or "").split("＋"))
        goals.append(str(turn.get("goal") or ""))
        fallback += int(bool(turn.get("fallback")))
        manual += int(bool(turn.get("manual_review")))
    return EpisodeTreatment(
        started=bool(turns),
        turns=len(turns),
        techniques=_dedupe(techniques, 10),
        goals=_dedupe(goals, 8),
        fallback_turns=fallback,
        manual_review_turns=manual,
    )


def _review(reviews: list[dict[str, Any]]) -> EpisodeReview:
    passed = 0
    last_reasons: list[str] = []
    for review in reviews:
        if review.get("passed") is True:
            passed += 1
        reasons = [str(item) for item in review.get("fail_reasons") or [] if str(item).strip()]
        if reasons:
            last_reasons = _dedupe(reasons, 4)
    return EpisodeReview(
        reviewed_turns=len(reviews),
        passed_turns=passed,
        fallback_used=any(bool(item.get("fallback")) for item in reviews),
        last_fail_reasons=last_reasons,
    )


def _key_facts(
    safety: EpisodeSafety,
    intake: EpisodeIntake,
    diagnosis: EpisodeDiagnosis | None,
    treatment: EpisodeTreatment,
) -> list[str]:
    facts: list[str] = []
    if intake.chief_complaints:
        facts.append("主诉：" + "、".join(intake.chief_complaints[:5]))
    scale = "；".join(
        f"{item.scale_name}={item.score}" + (f"（{item.threshold}）" if item.threshold else "")
        for item in intake.scales
        if item.score is not None
    )
    if scale:
        facts.append("量表：" + scale)
    if intake.patient_goals:
        facts.append("患者目标：" + "、".join(intake.patient_goals[:3]))
    if diagnosis is not None:
        name = " ".join(part for part in (diagnosis.primary_code, diagnosis.primary_label) if part)
        if name:
            facts.append("初步诊断：" + name)
        if diagnosis.therapy_type:
            facts.append("方案疗法：" + diagnosis.therapy_type)
    if treatment.turns:
        facts.append(f"治疗对话：{treatment.turns} 轮")
    if safety.max_risk_level >= 2 or safety.crisis_seen:
        facts.append(f"L1 风险等级：{safety.max_risk_level}")
    return facts[:10]


def _open_issues(session: Any, intake: EpisodeIntake, termination: TerminationReason) -> list[str]:
    issues: list[str] = []
    if intake.missing_dimensions:
        issues.append("待补充：" + "、".join(intake.missing_dimensions[:4]))
    if termination == "manual_review":
        issues.append("需要专业人员在人工复核后决定是否继续")
    if termination == "safety_stop":
        issues.append("安全事件已按 L1 处置，后续需要人工跟进")
    if termination == "model_error":
        issues.append("模型不可用导致周期中断，需重试")
    flags = [str(item) for item in _value(session, "internal_flags", []) or []]
    for flag in flags:
        if flag.startswith("l5_manual_review_required"):
            issues.append("L4 回复审核未通过，治疗回复需要人工确认")
        elif flag.startswith(("l3_turn_instruction_failed", "l4_turn_planning_failed")):
            issues.append("动态治疗指令不可用，本轮未生成回复")
        elif flag.startswith("icd10_tree_"):
            issues.append("ICD-10 候选生成未完成，需要人工复核")
    return _dedupe(issues, 8)


def _report_hash(report: Any) -> str:
    if report is None:
        return ""
    receipt = _value(report, "l3_validation")
    payload_hash = str(getattr(receipt, "payload_hash", "") or "")
    if payload_hash:
        return payload_hash
    try:
        encoded = json.dumps(report.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    except Exception:
        return ""
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _narrative(
    summary: EpisodeSummary,
    intake: EpisodeIntake,
    diagnosis: EpisodeDiagnosis | None,
    started_at: str,
    ended_at: str,
) -> str:
    label = TERMINATION_LABELS.get(summary.termination, summary.termination)
    parts = [
        f"第{summary.cycle_index}期诊疗周期（{started_at[:10]} 至 {ended_at[:10]}，{label}）。"
    ]
    if intake.chief_complaints:
        parts.append("主诉为" + "、".join(intake.chief_complaints[:5]) + "。")
    scale = summary.scale_line()
    if scale:
        parts.append("量表结果：" + scale + "。")
    if intake.patient_goals:
        parts.append("患者目标为" + "、".join(intake.patient_goals[:3]) + "。")
    if diagnosis is not None:
        name = " ".join(part for part in (diagnosis.primary_code, diagnosis.primary_label) if part)
        if name:
            parts.append("L3 复核结论为" + name + "。")
        if diagnosis.therapy_type:
            therapy = diagnosis.therapy_type
            if diagnosis.plugins:
                therapy += "（插件：" + "、".join(diagnosis.plugins[:3]) + "）"
            parts.append("采用" + therapy + "。")
    if summary.treatment.started:
        text = f"治疗期共完成 {summary.treatment.turns} 轮对话"
        if summary.treatment.fallback_turns:
            text += f"，其中 {summary.treatment.fallback_turns} 轮使用兜底回复"
        if summary.treatment.manual_review_turns:
            text += f"，{summary.treatment.manual_review_turns} 轮转人工复核"
        parts.append(text + "。")
    else:
        parts.append("本次周期未进入治疗对话。")
    if summary.open_issues:
        parts.append("未结事项：" + "；".join(summary.open_issues[:3]) + "。")
    return "".join(parts)


def build_episode_summary(
    session: "PipelineSession",
    *,
    patient_ref: str,
    cycle_index: int,
    termination: TerminationReason = "unknown",
    termination_detail: str = "",
    episode_id: str | None = None,
    now: str | None = None,
) -> EpisodeSummary:
    """把一个已结束（或明确收尾）的会话压缩为一条可持久化的周期记忆。"""
    if cycle_index < 1:
        raise ValueError("cycle_index 必须从 1 开始")
    if not patient_ref.strip():
        raise ValueError("patient_ref 不能为空")

    ended_at = now or utc_now()
    intake = _intake(_value(session, "clinical_intake"))
    diagnosis = _diagnosis(_value(session, "diagnostic_report"), _value(session, "l4_treatment_plan"))
    safety = _safety(session)
    treatment = _treatment(list(_value(session, "l4_turns", []) or []))
    review = _review(list(_value(session, "l5_reviews", []) or []))
    started_at = str(_value(session, "created_at", ended_at) or ended_at)

    summary = EpisodeSummary(
        episode_id=episode_id or f"EP-{cycle_index:04d}-{uuid.uuid4().hex[:8]}",
        patient_ref=patient_ref.strip(),
        cycle_index=cycle_index,
        session_id=str(_value(session, "session_id", "")),
        started_at=started_at,
        ended_at=ended_at,
        termination=termination,
        termination_detail=termination_detail[:300],
        final_route=str(_value(session, "route", "")),
        safety=safety,
        intake=intake,
        diagnosis=diagnosis,
        treatment=treatment,
        review=review,
        key_facts=_key_facts(safety, intake, diagnosis, treatment),
        open_issues=_open_issues(session, intake, termination),
        trace=EpisodeTrace(
            l2_session_id=_value(session, "l2_session_id"),
            l4_session_id=_value(session, "l4_session_id"),
            evidence_ids=_dedupe(
                [
                    str(getattr(node, "evidence_id", ""))
                    for node in (
                        _value(_value(session, "clinical_intake"), "evidence_nodes", []) or []
                    )
                ],
                100,
            ),
            report_hash=_report_hash(_value(session, "diagnostic_report")),
            internal_flags=_dedupe(
                [str(item) for item in _value(session, "internal_flags", []) or []], 20
            ),
        ),
        created_at=ended_at,
    )
    summary = summary.model_copy(
        update={"narrative": _narrative(summary, intake, diagnosis, started_at, ended_at)}
    )
    summary = summary.model_copy(
        update={"next_session_prompt": build_memory_prompt([summary])}
    )
    return summary.sealed()
