from __future__ import annotations

from datetime import datetime, timezone

import pytest

from layers.layer2 import (
    L2AssessmentService,
    L2EntranceGuardError,
    L2ExitGuardError,
    L2ToL3Adapter,
)
from layers.layer2.profile import ProfileIngestor
from layers.layer2.profile.sufficiency import missing_dimensions
from layers.layer2.schemas import (
    ClinicalIntake,
    L2SessionState,
    SemanticAnalysis,
    SemanticCandidate,
    StructuredFieldCandidate,
)
from tests.scan_test_double import controlled_scan, seed_saved_intake


def safe_passport(session_id: str = "l2-flow", **overrides) -> dict:
    passport = {
        "schema_version": "1.0",
        "layer_id": "L1",
        "session_id": session_id,
        "message_id": "test-message",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "risk_level": 1,
        "safety_flag": "pass",
        "crisis_flag": False,
        "decision_path": "normal",
        "security_event": {
            "detected": False,
            "event_type": "",
            "severity": 0,
            "matched_patterns": [],
        },
        "sensitive_topics": [],
        "flags": [],
        "structured_labels": {
            "scale_skip_list": [],
            "asq": {"status": "negative"},
            "bssa": {"status": "not_started"},
            "l2_handoff": {
                "ordinary_care_allowed": True,
                "baseline_asq_status": "negative",
            },
        },
        "execution": {
            "route": "l2",
            "terminal": False,
            "applied_controls": [],
        },
        "guard": {"status": "pass", "can_call_l2": True},
    }
    structured_override = overrides.pop("structured_labels", None)
    passport.update(overrides)
    if structured_override is not None:
        passport["structured_labels"].update(structured_override)
    if "decision_path" not in overrides:
        if passport.get("crisis_flag") is True:
            passport["decision_path"] = "clinical_crisis"
        elif "require_safety_followup" in passport.get("flags", []):
            passport["decision_path"] = "safety_followup"
        elif passport.get("security_event", {}).get("detected") is True:
            passport["decision_path"] = "security_reject"
    return passport


def test_information_sufficiency_requires_shared_l2_l3_diagnostic_fields():
    state = L2SessionState(
        session_id="shared-contract",
        safety_passport=safe_passport("shared-contract"),
    )
    state.diagnostic_context.symptom_duration_days = 21
    state.diagnostic_context.functional_impairment = True

    missing = missing_dimensions(state)

    assert "躁狂或轻躁狂史" in missing
    assert "物质、药物或躯体疾病影响" in missing
    assert "精神病性症状筛查" in missing


def test_therapy_features_are_evidence_bound_and_forwarded_to_l3():
    patient_text = (
        "失眠是我的主要困扰，已经四个月，而且我会做重复仪式。"
        "这已经影响工作；我从未少睡却不困，也不是药物或身体疾病导致，"
        "最近没有听到别人听不到的声音。"
    )
    state = L2SessionState(
        session_id="therapy-features",
        turn_index=1,
        safety_passport=safe_passport("therapy-features"),
    )
    analysis = SemanticAnalysis(
        input_type="free_narrative",
        structured_fields=[
            StructuredFieldCandidate(
                field="insomnia_chief_complaint",
                value=True,
                evidence_quote="失眠是我的主要困扰",
            ),
            StructuredFieldCandidate(
                field="chronic_months",
                value=4,
                evidence_quote="已经四个月",
            ),
            StructuredFieldCandidate(
                field="ritual_behaviors",
                value=True,
                evidence_quote="我会做重复仪式",
            ),
            StructuredFieldCandidate(
                field="symptom_duration_days", value=120,
                evidence_quote="已经四个月",
            ),
            StructuredFieldCandidate(
                field="functional_impairment", value=True,
                evidence_quote="影响工作",
            ),
            StructuredFieldCandidate(
                field="mania_or_hypomania_history", value=False,
                evidence_quote="我从未少睡却不困",
            ),
            StructuredFieldCandidate(
                field="substance_or_medical_cause", value=False,
                evidence_quote="不是药物或身体疾病导致",
            ),
            StructuredFieldCandidate(
                field="psychotic_symptoms", value=False,
                evidence_quote="没有听到别人听不到的声音",
            ),
        ],
    )
    ProfileIngestor().ingest(
        state,
        analysis=analysis,
        patient_text=patient_text,
        message_id="therapy-message",
    )
    intake = ClinicalIntake(
        session_id=state.session_id,
        current_stage="planning",
        motivation=state.motivation,
        diagnostic_context=state.diagnostic_context,
        evidence_nodes=state.evidence_nodes,
        information_sufficiency="sufficient",
        patient_confirmation="confirmed",
    )

    profile = L2ToL3Adapter().to_profile(intake)

    assert profile["insomnia_chief_complaint"] is True
    assert profile["chronic_months"] == 4
    assert profile["ritual_behaviors"] is True


def test_risk2_commands_are_verified_and_persist_until_explicit_clear():
    service = L2AssessmentService(scan_ask=controlled_scan)
    warned = safe_passport(
        "persistent-control",
        risk_level=2,
        safety_flag="warn",
        flags=["avoid_trauma_probing"],
        structured_labels={"scale_skip_list": ["PCL-5"]},
        execution={
            "route": "l2",
            "terminal": False,
            "applied_controls": ["avoid_trauma_probing", "skip_scale:PCL-5"],
        },
    )
    sid = service.create_session(warned, session_id="persistent-control")
    service.update_safety_passport(sid, safe_passport("persistent-control"))

    state = service.get_session_snapshot(sid)
    assert "avoid_trauma_probing" in state.active_safety_controls
    assert "skip_scale:PCL-5" in state.active_safety_controls
    assert state.scale_results == {}

    cleared = safe_passport(
        "persistent-control",
        execution={
            "route": "l2",
            "terminal": False,
            "applied_controls": [],
            "clear_controls": ["avoid_trauma_probing", "skip_scale:PCL-5"],
        },
    )
    service.update_safety_passport(sid, cleared)
    state = service.get_session_snapshot(sid)
    assert "avoid_trauma_probing" not in state.active_safety_controls
    assert "skip_scale:PCL-5" not in state.active_safety_controls
    assert state.scale_results == {}


def test_incomplete_safety_assessment_cannot_be_delegated_to_l2():
    service = L2AssessmentService(scan_ask=controlled_scan)
    passport = safe_passport(
        "one-shot-followup",
        risk_level=2,
        safety_flag="warn",
        risk_types=["suicidal_ideation"],
        decision_path="safety_assessment",
        flags=["monitor_suicidal_ideation"],
        structured_labels={
            "asq": {"status": "in_progress"},
            "l2_handoff": {
                "ordinary_care_allowed": False,
                "baseline_asq_status": "positive",
            },
        },
        execution={
            "route": "l1",
            "terminal": False,
            "commands": ["monitor_suicidal_ideation"],
            "applied_controls": ["monitor_suicidal_ideation"],
        },
        guard={"status": "pass", "can_call_l2": False},
    )

    with pytest.raises(L2EntranceGuardError):
        service.create_session(passport, session_id="one-shot-followup")


def test_guard_rejects_risk2_when_l1_command_has_no_execution_receipt():
    service = L2AssessmentService(scan_ask=controlled_scan)
    bad = safe_passport(
        "bad-control",
        risk_level=2,
        safety_flag="warn",
        flags=["avoid_trauma_probing"],
    )
    with pytest.raises(L2EntranceGuardError):
        service.create_session(bad, session_id="bad-control")


def test_guard_rejects_wrong_session_and_unsupported_control():
    service = L2AssessmentService(scan_ask=controlled_scan)
    wrong_session = safe_passport("another-session")
    with pytest.raises(L2EntranceGuardError):
        service.create_session(wrong_session, session_id="expected-session")

    unsupported = safe_passport(
        "unsupported-control",
        execution={
            "route": "l2",
            "terminal": False,
            "applied_controls": ["unknown_control"],
        },
    )
    with pytest.raises(L2EntranceGuardError):
        service.create_session(unsupported, session_id="unsupported-control")


def test_each_patient_message_must_match_a_fresh_l1_message_binding():
    service = L2AssessmentService(scan_ask=controlled_scan)
    sid = service.create_session(
        safe_passport("fresh-binding"), session_id="fresh-binding"
    )

    wrong = service.handle_message(sid, "最近压力有点大。", message_id="wrong")
    assert wrong.accepted is False
    assert wrong.error_code == "L2_SAFETY_MESSAGE_BINDING_INVALID"

    accepted = service.handle_message(
        sid, "最近压力有点大。", message_id="test-message"
    )
    assert accepted.accepted is True
    replayed = service.handle_message(
        sid, "换一条没有经过L1的新消息。", message_id="test-message"
    )
    assert replayed.accepted is False
    assert replayed.error_code == "L2_SAFETY_MESSAGE_BINDING_INVALID"


def test_exit_guard_rejects_evidence_bound_to_wrong_profile_field():
    service = L2AssessmentService(scan_ask=controlled_scan)
    sid = service.create_session(safe_passport())
    service.store.replace(seed_saved_intake(service.get_session_snapshot(sid)))
    intake = service.confirm_profile(sid, "continue")
    symptom = intake.key_symptoms_extracted[0]
    unrelated = next(
        node for node in intake.evidence_nodes
        if not node.target_path.startswith(f"symptoms.{symptom.symptom}")
    )
    symptom.sources = [unrelated.evidence_id]
    symptom.patient_quotes = [unrelated.quote]

    with pytest.raises(L2ExitGuardError, match="指向其他画像字段"):
        L2ToL3Adapter().assert_valid(intake)


@pytest.mark.parametrize("field", [
    "emotions", "cognitive_patterns", "patient_goals", "key_narratives",
    "functional_impairments", "focus_topics", "change_talk", "sustain_talk",
])
def test_fact_evidence_tracks_actual_index_for_new_and_merged_values(field):
    state = L2SessionState(
        session_id=f"evidence-index-{field}",
        safety_passport=safe_passport(f"evidence-index-{field}"),
    )
    state.turn_index = 1
    ingestor = ProfileIngestor()
    ingestor.ingest(
        state,
        analysis=SemanticAnalysis(input_type="free_narrative", **{
            field: [
                SemanticCandidate(value="甲", evidence_quote="甲一"),
                SemanticCandidate(value="乙", evidence_quote="乙一"),
                SemanticCandidate(value="甲", evidence_quote="甲二"),
            ],
        }),
        patient_text="甲一 乙一 甲二",
        message_id="first",
    )
    state.turn_index = 2
    ingestor.ingest(
        state,
        analysis=SemanticAnalysis(input_type="free_narrative", **{
            field: [SemanticCandidate(value="甲", evidence_quote="甲三")],
        }),
        patient_text="甲三",
        message_id="second",
    )

    facts = getattr(state, field)
    evidence = {node.evidence_id: node for node in state.evidence_nodes}
    assert [fact.value for fact in facts] == ["甲", "乙"]
    assert [evidence[source].target_path for source in facts[0].sources] == [
        f"{field}.0", f"{field}.0", f"{field}.0",
    ]
    assert [evidence[source].target_path for source in facts[1].sources] == [
        f"{field}.1",
    ]


@pytest.mark.parametrize("wrong_path", ["key_narratives.3", "key_narratives.1"])
def test_exit_guard_rejects_fact_evidence_at_wrong_index(wrong_path):
    service = L2AssessmentService(scan_ask=controlled_scan)
    sid = service.create_session(safe_passport())
    service.store.replace(seed_saved_intake(service.get_session_snapshot(sid)))
    intake = service.confirm_profile(sid, "continue")
    assert len(intake.key_narratives) >= 2
    source = intake.key_narratives[0].sources[0]
    node = next(item for item in intake.evidence_nodes if item.evidence_id == source)
    assert node.target_path == "key_narratives.0"
    node.target_path = wrong_path

    with pytest.raises(L2ExitGuardError, match="key_narratives 的证据指向其他画像字段"):
        L2ToL3Adapter().assert_valid(intake)
