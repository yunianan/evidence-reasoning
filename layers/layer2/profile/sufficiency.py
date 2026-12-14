from layers.layer2.schemas import L2SessionState
from shared.clinical_profile import scan_anchored_directions, scan_profile_gaps
from shared.l2_l3_contract import missing_required_context_fields


def missing_dimensions(state: L2SessionState) -> list[str]:
    if state.scan_profile is not None:
        flags = state.flags + state.active_safety_controls
        branches = scan_anchored_directions(state.scan_profile, flags)
        if not branches:
            return ["支持具体评估方向的患者经历及时间或情境"]
        return min((scan_profile_gaps(state.scan_profile, flags, branch) for branch in branches), key=len)

    missing: list[str] = []
    if not state.focus_topics:
        missing.append("患者确认的当前重点")
    if len(state.symptoms) < 3:
        missing.append("至少3条有患者原话支持的关键症状")
    missing.extend(
        item.missing_label
        for item in missing_required_context_fields(state.diagnostic_context)
    )
    relevant = [
        item for item in state.scale_results.values()
        if item.status not in {"not_started", "skipped"}
    ]
    if relevant and not any(
        item.status in {"completed", "declined"} for item in relevant
    ):
        missing.append("相关量表完成或明确拒绝")
    if not state.patient_goals:
        missing.append("患者优先目标")
    if any(
        score is None for score in (
            state.motivation.importance,
            state.motivation.confidence,
            state.motivation.readiness,
        )
    ):
        missing.append("改变动机三项评分")
    return missing


def is_sufficient(state: L2SessionState) -> bool:
    return not missing_dimensions(state)
