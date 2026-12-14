"""Project the active interview and ICD-10 evidence for a clinical reviewer."""

from layers.layer2.scan_assessment import (
    DIRECTIONS, NODE_GOALS, PROFILE_BRANCH_FIELDS, QUESTIONS, SCAN_COMMON_FIELDS,
)
from layers.layer2.schemas import ClinicalIntake
from orchestration.schemas import PipelineSession
from shared.clinical_profile import ScanProfile


FIELD_LABELS = {
    **QUESTIONS,
    **NODE_GOALS,
    **{field: label for fields in PROFILE_BRANCH_FIELDS.values() for field, label in fields.items()},
    "chief_complaint": "主要困扰",
    "onset": "起始时间",
    "frequency": "出现频率",
    "distress": "困扰程度",
    "impact_work_study": "工作或学习影响",
    "impact_home_self_care": "家庭生活或自理影响",
    "impact_social": "社交影响",
    "recovery": "缓解或恢复情况",
    "treatment_history": "既往就诊与治疗",
    "family_history": "相关家族病史",
    "example": "典型经历与情境",
    "duration": "持续时间",
    "impact": "日常功能影响",
    "sleep_concern": "睡眠困扰",
}


def _profile_evidence_ids(profile: ScanProfile | None) -> set[str]:
    if profile is None:
        return set()
    observations = [item for field in profile.common_fields for item in field.observations]
    for direction in profile.directions:
        observations.extend(direction.evidence)
        observations.extend(item for field in direction.fields for item in field.observations)
    return {
        reference for item in observations
        for reference in (item.evidence_id, item.context_evidence_id) if reference
    }


def review_profile(session: PipelineSession, intake: ClinicalIntake | None) -> dict:
    profile = intake.scan_profile if intake else None
    tasks = intake.follow_up_tasks if intake else []
    evidence_ids = _profile_evidence_ids(profile)
    for task in tasks:
        evidence_ids.update(task.source_refs)
        evidence_ids.update(task.answer_evidence_refs)
    evidence_nodes = intake.evidence_nodes if intake else []

    def candidate(row, *, supported):
        return {
            "code": row["code"],
            "name": row["label"],
            "support": row.get("confidence"),
            "supported": supported,
            "missing_nodes": row.get("missing_nodes", []),
            "criteria": [
                {
                    "id": check["node_id"],
                    "question": check.get("question"),
                    "answer": check["answer"],
                    "clause": check.get("original_clause"),
                    "document": (check.get("source") or {}).get("document_id"),
                    "page": (check.get("source") or {}).get("pdf_page"),
                    "quotes": list(dict.fromkeys(item["quote"] for item in check.get("evidence", []))),
                }
                for check in row.get("path", [])
            ],
        }

    raw = session.l3_raw or {}
    tree = raw.get("model_result", {}) if raw.get("candidate_generation_method") == "icd10_tree" else {}
    candidates = [
        candidate(row, supported=row.get("output_status") == "criterion_supported_candidate")
        for row in tree.get("candidates", [])
    ]
    candidates.extend(candidate(row, supported=False) for row in tree.get("other_outcomes", []))
    review = session.diagnostic_report.icd10_review if session.diagnostic_report else None
    return {
        "session_id": session.session_id,
        "updated_at": session.updated_at,
        "scan_profile": profile.model_dump(mode="json") if profile else None,
        "common_field_order": list(SCAN_COMMON_FIELDS),
        "field_labels": FIELD_LABELS,
        "direction_labels": DIRECTIONS,
        "follow_up_tasks": [task.model_dump(mode="json") for task in tasks],
        "evidence_nodes": [
            node.model_dump(mode="json", include={"evidence_id", "quote", "turn_index", "message_id"})
            for node in evidence_nodes if node.evidence_id in evidence_ids
        ],
        "tree_session_id": tree.get("session_id"),
        "tree_status": tree.get("status"),
        "can_submit": (
            session.route == "MANUAL_REVIEW" and not review and tree.get("status") == "completed"
            and any(row["supported"] and (row["support"] or 0) >= 0.5 for row in candidates)
        ),
        "candidates": candidates,
        "review": review.model_dump(mode="json", exclude={"therapy"}) if review else None,
    }
