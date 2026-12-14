import json

from layers.layer2.evidence import EvidenceRegistry
from layers.layer2.schemas import ScaleResult, SemanticAnalysis, SemanticCandidate, StructuredFieldCandidate
from layers.layer2.profile import ProfileIngestor
from shared.scan_profile_fields import DIFFERENTIAL_DIRECTIONS, scan_intake_fields


def controlled_scan(prompt: str) -> str:
    context = json.loads(prompt.splitlines()[-1])
    if prompt.startswith("【SCAN 提问】"):
        return json.dumps({
            "node_id": context["node_id"], "strategy": "probe", "anchor": None, "lead_in": "",
            "question": context["reference_question"].split("？", 1)[0] + "？",
        })
    latest = context["transcript"][-1]
    node = context["current_node"]
    return json.dumps({
        "answer": {"status": "sufficient" if node else "not_asked", "quote": latest["text"], "missing": ""},
        "directions": [],
        "findings": [{"field": node["id"], "status": "reported", "message_id": latest["message_id"],
                      "quote": latest["text"]}] if node else [],
    })


def completed_scan_findings(branch, evidence, *, except_fields=()):
    return [
        {"field": key, "status": "denied" if key in DIFFERENTIAL_DIRECTIONS else "reported", **evidence}
        for key in scan_intake_fields(branch, set(), avoid_trauma=False)
        if key not in except_fields
    ]


def seed_saved_intake(state):
    """给下游测试提供已归档的结构化画像，与当前 SCAN 访谈解耦。"""
    statements = [
        "最近三周我每天都很低落，没有兴趣，也没有精力，已经影响了工作。",
        "没有少睡不困的经历，症状和药物、物质、疾病无关，也没有异常感知。",
        "我想先改善情绪，恢复工作状态。重要性8分，信心6分，准备度7分。",
    ]
    first, second, third = statements
    analyses = [
        SemanticAnalysis(
            input_type="free_narrative",
            symptoms=[SemanticCandidate(value=key, evidence_quote=first) for key in (
                "depressed_mood", "anhedonia", "fatigue",
            )],
            focus_topics=[SemanticCandidate(value="情绪低落", evidence_quote=first)],
            key_narratives=[SemanticCandidate(value=first, evidence_quote=first)],
            structured_fields=[
                StructuredFieldCandidate(field="symptom_duration_days", value="三周", evidence_quote="三周"),
                StructuredFieldCandidate(field="functional_impairment", value=True, evidence_quote="已经影响了工作"),
            ],
        ),
        SemanticAnalysis(
            input_type="free_narrative",
            key_narratives=[SemanticCandidate(value=second, evidence_quote=second)],
            structured_fields=[StructuredFieldCandidate(field=key, value=False, evidence_quote=second) for key in (
                "mania_or_hypomania_history", "substance_or_medical_cause", "psychotic_symptoms",
            )],
        ),
        SemanticAnalysis(
            input_type="free_narrative",
            patient_goals=[SemanticCandidate(value="恢复工作状态", evidence_quote=third)],
            structured_fields=[StructuredFieldCandidate(field=key, value=value, evidence_quote=third) for key, value in (
                ("motivation_importance", 8), ("motivation_confidence", 6), ("motivation_readiness", 7),
            )],
        ),
    ]
    for index, (text, analysis) in enumerate(zip(statements, analyses, strict=True), 1):
        message_id = f"saved-{index}"
        state.turn_index = index
        state.messages.append({"role": "patient", "message_id": message_id, "text": text})
        ProfileIngestor().ingest(state, analysis=analysis, patient_text=text, message_id=message_id)
    scores = dict(enumerate([3, 3, 2, 2, 0, 2, 0, 0, 0], 1))
    evidence_ids = []
    for number, value in scores.items():
        message_id, text = f"saved-scale-{number}", str(value)
        state.messages.append({"role": "patient", "message_id": message_id, "text": text})
        evidence_ids.append(EvidenceRegistry.add_patient_evidence(
            state, message_id=message_id, quote=text,
            target_path=f"scale_results.PHQ-9.items.{number}", source_type="scale_item",
        ).evidence_id)
    state.scale_results["PHQ-9"] = ScaleResult(
        scale_name="PHQ-9", status="completed", items=scores, score=12, evidence_ids=evidence_ids,
    )
    state.current_stage = "planning"
    state.confirmation_status = "pending"
    return state
