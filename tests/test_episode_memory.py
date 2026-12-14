"""第五层汇总与 Memory：存储、外部文档、Prompt 与汇总的单元测试。"""

from __future__ import annotations

import json
import sqlite3

import pytest

from layers.layer2.schemas import (
    ClinicalIntake,
    DiagnosticContext,
    EvidenceNode,
    MotivationScores,
    ProfileFact,
    ScaleResult,
    SymptomEvidence,
)
from layers.layer4.schemas.l3_report import (
    Diagnosis,
    DiagnosticReport,
    PrimaryDiagnosis,
    RecommendedTherapy,
)
from memory import (
    EpisodeMemoryDocuments,
    EpisodeMemoryService,
    MemoryConflictError,
    MemoryIntegrityError,
    SqliteEpisodeMemoryStore,
    build_episode_summary,
    build_memory_prompt,
)
from memory.prompt import episode_line
from orchestration.schemas import PipelineSession


def _intake() -> ClinicalIntake:
    return ClinicalIntake(
        session_id="s-1",
        current_stage="planning",
        motivation=MotivationScores(importance=8, confidence=6, readiness=7),
        diagnostic_context=DiagnosticContext(
            symptom_duration_days=21, functional_impairment=True
        ),
        information_sufficiency="sufficient",
        patient_confirmation="confirmed",
        key_symptoms_extracted=[
            SymptomEvidence(
                symptom="情绪低落",
                sources=["EV-1"],
                patient_quotes=["最近三周我每天都很低落"],
            )
        ],
        emotions=[
            ProfileFact(value="低落", sources=["EV-1"], patient_quotes=["每天都很低落"])
        ],
        patient_goals=["恢复工作状态"],
        scale_results={
            "PHQ-9": ScaleResult(
                scale_name="PHQ-9", status="completed", score=14, threshold="中度"
            )
        },
        evidence_nodes=[
            EvidenceNode(
                evidence_id="EV-1",
                source_type="patient_message",
                message_id="m-1",
                turn_index=1,
                quote="最近三周我每天都很低落",
                target_path="symptoms.depressed_mood",
                created_by="llm_candidate_rule_verified",
            )
        ],
    )


def _report() -> DiagnosticReport:
    return DiagnosticReport(
        diagnostic_standard="WHO ICD-10",
        diagnosis=Diagnosis(
            primary=PrimaryDiagnosis(
                disorder="F32.1", label="中度抑郁发作", name="中度抑郁发作"
            )
        ),
        recommended_therapy=RecommendedTherapy(primary="CBT", addon=["行为激活"]),
        severity_level=2,
        verifier_routing="pass",
        candidate_confidence=0.82,
    )


def _session(session_id: str = "s-1", *, cycle: int = 1) -> PipelineSession:
    session = PipelineSession(
        session_id=session_id, patient_ref="patient-a", cycle_index=cycle
    )
    session.route = "ENDED"
    session.l1_passport = {
        "message_id": "m-1",
        "risk_level": 2,
        "safety_flag": "warn",
        "crisis_flag": False,
        "sensitive_topics": ["创伤"],
        "flags": ["avoid_trauma_probing"],
        "decision_path": "normal",
    }
    session.safety_events.append(dict(session.l1_passport))
    session.clinical_intake = _intake()
    session.diagnostic_report = _report()
    session.l4_turns = [
        {"turn_number": 1, "goal": "建立关系", "technique": "共情", "substage": "L4-L1"},
        {
            "turn_number": 2,
            "goal": "行为激活",
            "technique": "活动记录",
            "substage": "L4-L3",
            "fallback": True,
        },
    ]
    session.l5_reviews = [
        {"turn_number": 1, "reviewed": True, "passed": True, "fallback": False},
        {
            "turn_number": 2,
            "reviewed": True,
            "passed": False,
            "fallback": True,
            "fail_reasons": ["缺少共情"],
        },
    ]
    session.internal_flags.append("l5_manual_review_required")
    return session


def test_summary_extracts_traceable_fields_and_seals_checksum():
    summary = build_episode_summary(
        _session(), patient_ref="patient-a", cycle_index=1, termination="patient_exit"
    )

    assert summary.cycle_index == 1
    assert summary.intake.chief_complaints == ["情绪低落"]
    assert summary.scale_line() == "PHQ-9=14（中度）"
    assert summary.diagnosis is not None
    assert summary.diagnosis.primary_code == "F32.1"
    assert summary.diagnosis.therapy_type == "CBT"
    assert summary.treatment.turns == 2
    assert summary.treatment.fallback_turns == 1
    assert summary.review.passed_turns == 1
    assert summary.trace.evidence_ids == ["EV-1"]
    assert summary.trace.report_hash
    assert summary.verify_checksum()
    assert summary.next_session_prompt.startswith("【跨周期诊疗记忆")
    assert "L4 回复审核未通过" in summary.narrative
    # 封存是幂等的
    assert summary.sealed().checksum == summary.checksum


def test_summary_without_l3_or_treatment_is_still_valid():
    session = PipelineSession(session_id="s-empty", patient_ref="patient-a", cycle_index=1)
    summary = build_episode_summary(
        session, patient_ref="patient-a", cycle_index=1, termination="aborted"
    )

    assert summary.diagnosis is None
    assert summary.treatment.started is False
    assert summary.intake.evidence_count == 0
    assert "未进入治疗对话" in summary.narrative
    assert summary.verify_checksum()


def test_store_roundtrip_and_cycle_sequence(tmp_path):
    store = SqliteEpisodeMemoryStore(tmp_path / "memory.sqlite3")
    try:
        first = build_episode_summary(
            _session("s-1"), patient_ref="patient-a", cycle_index=1,
            termination="patient_exit",
        )
        store.save(first)
        assert store.get(first.episode_id) == first
        assert store.get_by_session("s-1") == first
        assert store.next_cycle_index("patient-a") == 2
        assert store.count("patient-a") == 1

        second = build_episode_summary(
            _session("s-2", cycle=2), patient_ref="patient-a", cycle_index=2,
            termination="patient_exit",
        )
        store.save(second)
        assert [item.cycle_index for item in store.list_for_patient("patient-a")] == [1, 2]
        assert [item.cycle_index for item in store.list_for_patient("patient-a", limit=1)] == [2]
        assert store.latest("patient-a").episode_id == second.episode_id
        events = store.audit_trail("patient-a")
        assert {item["event_type"] for item in events} == {"saved"}
    finally:
        store.close()


def test_store_rejects_duplicate_cycle_and_silent_rewrite(tmp_path):
    store = SqliteEpisodeMemoryStore(tmp_path / "memory.sqlite3")
    try:
        first = build_episode_summary(
            _session("s-1"), patient_ref="patient-a", cycle_index=1,
            termination="patient_exit",
        )
        store.save(first)
        other = build_episode_summary(
            _session("s-9"), patient_ref="patient-a", cycle_index=1,
            termination="patient_exit",
        )
        with pytest.raises(MemoryConflictError):
            store.save(other)

        changed = first.model_copy(
            update={"narrative": "被改写的总结", "checksum": ""}
        )
        with pytest.raises(MemoryConflictError):
            store.save(changed)
    finally:
        store.close()


def test_store_detects_tampered_row(tmp_path):
    path = tmp_path / "memory.sqlite3"
    store = SqliteEpisodeMemoryStore(path)
    summary = build_episode_summary(
        _session(), patient_ref="patient-a", cycle_index=1, termination="patient_exit"
    )
    store.save(summary)
    store.close()

    conn = sqlite3.connect(path)
    payload = json.loads(
        conn.execute("SELECT summary_json FROM episode_memory").fetchone()[0]
    )
    payload["narrative"] = "篡改后的内容"
    conn.execute(
        "UPDATE episode_memory SET summary_json = ?", (json.dumps(payload, ensure_ascii=False),)
    )
    conn.commit()
    conn.close()

    reopened = SqliteEpisodeMemoryStore(path)
    try:
        with pytest.raises(MemoryIntegrityError):
            reopened.get(summary.episode_id)
    finally:
        reopened.close()


def test_delete_patient_removes_records(tmp_path):
    store = SqliteEpisodeMemoryStore(tmp_path / "memory.sqlite3")
    try:
        summary = build_episode_summary(
            _session(), patient_ref="patient-a", cycle_index=1, termination="patient_exit"
        )
        store.save(summary)
        assert store.delete_patient("patient-a") == 1
        assert store.count("patient-a") == 0
        assert store.next_cycle_index("patient-a") == 1
        assert store.audit_trail("patient-a")[0]["event_type"] == "deleted_patient"
    finally:
        store.close()


def test_documents_write_read_and_rebuild(tmp_path):
    documents = EpisodeMemoryDocuments(tmp_path / "docs")
    store = SqliteEpisodeMemoryStore(tmp_path / "memory.sqlite3")
    try:
        summary = build_episode_summary(
            _session(), patient_ref="patient-a", cycle_index=1, termination="patient_exit"
        )
        written = documents.write(summary)

        assert written.episode.exists()
        assert written.jsonl.exists()
        assert written.index.exists()
        text = written.episode.read_text(encoding="utf-8")
        assert "下一期 Prompt 输入" in text
        assert summary.episode_id in text
        assert "校验和" in text
        assert written.jsonl.read_text(encoding="utf-8").count("\n") == 1

        assert [item.episode_id for item in documents.read_records("patient-a")] == [
            summary.episode_id
        ]

        rebuilt = SqliteEpisodeMemoryStore(tmp_path / "rebuilt.sqlite3")
        try:
            assert documents.hydrate(rebuilt) == 1
            assert rebuilt.get(summary.episode_id).checksum == summary.checksum
            assert documents.hydrate(rebuilt) == 0
        finally:
            rebuilt.close()
    finally:
        store.close()


def test_documents_detect_tampered_jsonl(tmp_path):
    documents = EpisodeMemoryDocuments(tmp_path / "docs")
    summary = build_episode_summary(
        _session(), patient_ref="patient-a", cycle_index=1, termination="patient_exit"
    )
    written = documents.write(summary)
    payload = json.loads(written.jsonl.read_text(encoding="utf-8").splitlines()[0])
    payload["narrative"] = "外部文档被手工修改"
    written.jsonl.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")

    with pytest.raises(MemoryIntegrityError):
        documents.read_records("patient-a")


def test_memory_prompt_is_bounded_and_marked_read_only(tmp_path):
    store = SqliteEpisodeMemoryStore(tmp_path / "memory.sqlite3")
    documents = EpisodeMemoryDocuments(tmp_path / "docs")
    service = EpisodeMemoryService(store=store, documents=documents, enabled=True)
    try:
        for cycle in range(1, 6):
            session = _session(f"s-{cycle}", cycle=cycle)
            service.record(session, termination="patient_exit")
        recall = service.recall("patient-a", max_episodes=3)

        assert recall.source == "database"
        assert recall.total_cycles == 5
        assert [item.cycle_index for item in recall.episodes] == [3, 4, 5]
        assert "不是本轮患者事实" in recall.prompt
        assert "第3期" in recall.prompt and "第1期" not in recall.prompt
        assert len(recall.prompt) <= 1800
        context = recall.to_l2_context()
        assert context["total_prior_cycles"] == 5
        assert context["prior_cycles"][-1]["cycle_index"] == 5
    finally:
        store.close()


def test_memory_prompt_rejects_tiny_budget():
    with pytest.raises(ValueError):
        build_memory_prompt([], max_chars=100)
    assert build_memory_prompt([]) == ""


def test_recall_falls_back_to_external_documents(tmp_path):
    store = SqliteEpisodeMemoryStore(tmp_path / "memory.sqlite3")
    documents = EpisodeMemoryDocuments(tmp_path / "docs")
    summary = build_episode_summary(
        _session(), patient_ref="patient-a", cycle_index=1, termination="patient_exit"
    )
    documents.write(summary)

    service = EpisodeMemoryService(
        store=store, documents=documents, enabled=True
    )
    try:
        recall = service.recall("patient-a")
        assert recall.source == "documents"
        assert recall.cycles == 1
        assert store.count("patient-a") == 1
    finally:
        store.close()


def test_record_is_idempotent_per_session(tmp_path):
    store = SqliteEpisodeMemoryStore(tmp_path / "memory.sqlite3")
    documents = EpisodeMemoryDocuments(tmp_path / "docs")
    service = EpisodeMemoryService(store=store, documents=documents, enabled=True)
    try:
        session = _session()
        first = service.record(session, termination="patient_exit")
        second = service.record(session, termination="patient_exit")

        assert first.duplicate is False
        assert second.duplicate is True
        assert first.summary.episode_id == second.summary.episode_id
        assert store.count("patient-a") == 1
    finally:
        store.close()


def test_disabled_service_is_a_noop(tmp_path):
    service = EpisodeMemoryService(enabled=False)
    try:
        session = _session()
        assert service.record(session, termination="patient_exit") is None
        recall = service.recall("patient-a")
        assert recall.source == "none" and recall.prompt == ""
        assert service.next_cycle_index("patient-a") == 1
        assert service.count("patient-a") == 0
    finally:
        service.close()


def test_episode_line_keeps_cycle_and_termination():
    summary = build_episode_summary(
        _session(), patient_ref="patient-a", cycle_index=3, termination="manual_review"
    )
    line = episode_line(summary)
    assert line.startswith("第3期")
    assert "人工复核" in line
    assert "PHQ-9=14" in line


def test_reindex_and_forget_cli(tmp_path, capsys):
    from memory import forget, reindex

    documents = EpisodeMemoryDocuments(tmp_path / "docs")
    summary = build_episode_summary(
        _session(), patient_ref="patient-a", cycle_index=1, termination="patient_exit"
    )
    documents.write(summary)
    db_path = tmp_path / "rebuilt.sqlite3"

    assert reindex.main(["--db", str(db_path), "--docs", str(documents.root)]) == 0
    store = SqliteEpisodeMemoryStore(db_path)
    try:
        assert store.get(summary.episode_id) is not None
    finally:
        store.close()

    assert forget.main(
        ["--patient", "patient-a", "--db", str(db_path), "--docs", str(documents.root)]
    ) == 1
    assert documents.patient_dir("patient-a").exists()

    assert forget.main(
        [
            "--patient", "patient-a",
            "--db", str(db_path),
            "--docs", str(documents.root),
            "--yes",
        ]
    ) == 0
    assert not documents.patient_dir("patient-a").exists()
    store = SqliteEpisodeMemoryStore(db_path)
    try:
        assert store.count("patient-a") == 0
    finally:
        store.close()
    assert "已删除" in capsys.readouterr().out
