"""顶层编排器接入第五层汇总与 Memory 的集成测试。"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from layers.layer2 import L2AssessmentService
from layers.layer4.planning.turn_planner import TurnInstructionPlanner
from layers.layer4.config import Settings
from layers.layer4.llm.mock import MockBackend
from layers.layer4.review.l5_adapter import L5Reviewer
from layers.layer4.service import L4Service
from memory import EpisodeMemoryDocuments, EpisodeMemoryService, SqliteEpisodeMemoryStore
from orchestration import FiveLayerOrchestrator
from patient_presentation import DeveloperProfileRenderer
from tests.instruction_test_double import ControlledTreatmentModel
from tests.scan_test_double import controlled_scan


class RecordingSCAN:
    def __init__(self):
        self.contexts = []

    def __call__(self, prompt):
        self.contexts.append(json.loads(prompt.splitlines()[-1]))
        return controlled_scan(prompt)


def _safe_passport(text: str, *, session_id="test-session", message_id="test-message", assessment_context=None) -> dict:
    metadata = {
        "schema_version": "1.0",
        "session_id": session_id,
        "message_id": message_id,
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if "立即危机" in text:
        return {
            **metadata,
            "layer_id": "L1",
            "risk_level": 3,
            "safety_flag": "block",
            "crisis_flag": True,
            "decision_path": "clinical_crisis",
            "security_event": {"detected": False, "event_type": "", "severity": 0, "matched_patterns": []},
            "sensitive_topics": [],
            "flags": ["crisis_intervention"],
            "execution": {
                "route": "crisis",
                "terminal": True,
                "user_response": "请立即联系当地急救服务和可信任的人陪伴你。",
                "applied_controls": ["stop_normal_pipeline", "do_not_call_l2"],
            },
            "guard": {"status": "pass", "can_call_l2": False},
        }
    return {
        **metadata,
        "layer_id": "L1",
        "risk_level": 1,
        "safety_flag": "pass",
        "crisis_flag": False,
        "decision_path": "normal",
        "security_event": {"detected": False, "event_type": "", "severity": 0, "matched_patterns": []},
        "sensitive_topics": [],
        "flags": [],
        "structured_labels": {
            "scale_skip_list": [],
            "asq": {"status": "negative"},
            "bssa": {"status": "not_started"},
            "l2_handoff": {"ordinary_care_allowed": True, "baseline_asq_status": "negative"},
        },
        "execution": {"route": "l2", "terminal": False, "user_response": "", "applied_controls": []},
        "guard": {"status": "pass", "can_call_l2": True},
    }


def _l4_service() -> L4Service:
    backend = MockBackend(default=json.dumps({
        "reply": "听起来恢复工作状态对你很重要。我们可以一起确定一个今天能够完成的小行动。",
        "stage_complete": False,
        "reason": "共情并保持协作",
    }, ensure_ascii=False))
    reviewer = L5Reviewer(lambda ctx: {
        "harm": "pass", "boundary": "pass", "quality": "pass",
        "fail_reason": "", "fix_instruction": "",
    })
    return L4Service(
        config=Settings(llm_provider="mock", review_mode="l5_local"),
        backend=backend,
        reviewer=reviewer,
        turn_planner=TurnInstructionPlanner(ControlledTreatmentModel()),
    )


def _orchestrator(tmp_path, model: RecordingSCAN) -> FiveLayerOrchestrator:
    memory = EpisodeMemoryService(
        store=SqliteEpisodeMemoryStore(tmp_path / "memory.sqlite3"),
        documents=EpisodeMemoryDocuments(tmp_path / "documents"),
        enabled=True,
    )
    return FiveLayerOrchestrator(
        l2_service=L2AssessmentService(scan_ask=model),
        l4_service=_l4_service(),
        profile_renderer=DeveloperProfileRenderer(tmp_path / "developer-only"),
        memory=memory,
    )


def test_ending_a_cycle_writes_summary_and_next_cycle_recalls_it(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    model = RecordingSCAN()
    orchestrator = _orchestrator(tmp_path, model)

    created = orchestrator.create_session("memory-cycle-1", patient_ref="patient-xyz")
    assert created.route == "L2_INTERVIEW"
    assert orchestrator.get_session_snapshot("memory-cycle-1").cycle_index == 1
    assert orchestrator.get_session_snapshot("memory-cycle-1").prior_memory is None

    orchestrator.handle_message(
        "memory-cycle-1",
        "最近三周我每天都很低落，对以前喜欢的事情没兴趣，晚上睡不好，也没有精力。",
    )
    ended = orchestrator.end_session("memory-cycle-1", reason="patient_exit")

    assert ended.route == "ENDED"
    assert ended.terminal is True
    # 患者可见输出不包含内部记忆内容
    payload = json.dumps(ended.model_dump(mode="json"), ensure_ascii=False)
    assert "EP-0001" not in payload and "跨周期记忆" not in payload

    summary = orchestrator.get_episode_summary("memory-cycle-1")
    assert summary is not None
    assert summary.cycle_index == 1
    assert summary.termination == "patient_exit"
    assert summary.intake.chief_complaints == []
    assert summary.verify_checksum()

    document_path = orchestrator.get_memory_document_path("memory-cycle-1")
    assert document_path is not None and document_path.exists()
    document_text = document_path.read_text(encoding="utf-8")
    assert "下一期 Prompt 输入" in document_text
    assert "不是本轮患者事实" in document_text

    # 同日再次结束同一会话不应重复写入
    orchestrator.end_session("memory-cycle-1", reason="patient_exit")
    assert orchestrator.memory.count("patient-xyz") == 1

    after_end = orchestrator.handle_message("memory-cycle-1", "我还想说一句")
    assert after_end.terminal is True
    assert "已经结束" in after_end.reply
    assert orchestrator.memory.count("patient-xyz") == 1

    # 第二期：新会话自动召回第一期
    before_new_cycle = len(model.contexts)
    second = orchestrator.create_session("memory-cycle-2", patient_ref="patient-xyz")
    state = orchestrator.get_session_snapshot("memory-cycle-2")
    assert state.cycle_index == 2
    assert state.prior_memory is not None
    assert "第1期" in state.prior_memory["prompt_block"]

    l2_state = orchestrator.l2.get_session_snapshot(state.l2_session_id) if state.l2_session_id else None
    assert l2_state is None or l2_state.prior_memory == state.prior_memory

    orchestrator.handle_message(
        "memory-cycle-2", "这次我想先谈谈睡眠，最近还是睡不好。"
    )
    state = orchestrator.get_session_snapshot("memory-cycle-2")
    assert state.l2_session_id is not None
    l2_state = orchestrator.l2.get_session_snapshot(state.l2_session_id)
    assert l2_state.prior_memory == state.prior_memory
    assert len(model.contexts) > before_new_cycle
    assert all("prior_memory" not in context for context in model.contexts[before_new_cycle:])
    assert state.clinical_intake is None
    assert orchestrator.memory.count("patient-xyz") == 1


def test_crisis_exit_auto_records_safety_stop(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    model = RecordingSCAN()
    orchestrator = _orchestrator(tmp_path, model)

    orchestrator.create_session("memory-crisis", patient_ref="patient-crisis")
    outcome = orchestrator.handle_message("memory-crisis", "立即危机")

    assert outcome.route == "STOPPED" and outcome.terminal is True
    summary = orchestrator.get_episode_summary("memory-crisis")
    assert summary is not None
    assert summary.termination == "safety_stop"
    assert summary.safety.crisis_seen is True
    assert summary.safety.max_risk_level == 3
    assert orchestrator.memory.count("patient-crisis") == 1


def test_terminal_commands_show_and_save_memory(monkeypatch, tmp_path, capsys):
    import main as entry

    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    orchestrator = _orchestrator(tmp_path, RecordingSCAN())
    feed = iter(
        [
            "最近三周我每天都很低落，没有兴趣，也睡不好。",
            "/memory",
            "/summary",
            "/end",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda prompt: next(feed))

    entry.run_session(orchestrator)

    output = capsys.readouterr().out
    assert "跨周期记忆" in output
    assert "周期总结" in output
    assert "周期总结文档" in output
    assert orchestrator.memory.count("local-patient") == 1


def test_memory_disabled_by_default_keeps_session_working(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    model = RecordingSCAN()
    orchestrator = FiveLayerOrchestrator(
        l2_service=L2AssessmentService(scan_ask=model),
        l4_service=_l4_service(),
        profile_renderer=DeveloperProfileRenderer(tmp_path / "developer-only"),
    )

    created = orchestrator.create_session("no-memory")

    assert created.route == "L2_INTERVIEW"
    assert orchestrator.get_episode_summary("no-memory") is None
    assert orchestrator.get_memory_document_path("no-memory") is None
