import json

import pytest

from layers.layer2 import L2AssessmentService
from layers.layer2.scan_assessment import (
    FOLLOWUP_QUESTIONS, QUESTIONS, ScanHistory, advance_scan_assessment, phrase_scan_question,
)
from layers.layer2.schemas import ScaleResult
from orchestration import FiveLayerOrchestrator
from tests.scan_test_double import completed_scan_findings, controlled_scan
from tests.test_top_level_orchestrator import _orchestrator, _safe_passport


def judgment(context, status="not_asked", fields=(), directions=(), missing=""):
    latest = context["transcript"][-1]
    evidence = {"message_id": latest["message_id"], "quote": latest["text"]}
    return {
        "answer": {"status": status, "quote": latest["text"], "missing": missing},
        "directions": [{"id": key, **evidence} for key in directions],
        "findings": [{"field": key, "status": verdict, **evidence} for key, verdict in fields],
    }


def test_pending_node_survives_resume_and_spontaneous_information_is_not_asked_again(monkeypatch, tmp_path):
    calls = []

    def ask(prompt):
        data = json.loads(prompt.splitlines()[-1])
        calls.append(data)
        if prompt.startswith("【SCAN 提问】"):
            if data["style"] == "clarify":
                assert data["node_id"] == "example" and data["missing"] == "具体发生的事情"
                return json.dumps({
                    "node_id": "example", "strategy": "probe", "lead_in": "",
                    "anchor": {"message_id": data["recent_dialogue"][-1]["message_id"], "quote": "差不多三周了"},
                    "question": "这三周里，哪一次最让你觉得难应付？",
                })
            return controlled_scan(prompt)
        text = data["transcript"][-1]["text"]
        if text == "说不清，差不多三周了。":
            assert data["current_node"]["id"] == "example"
            return json.dumps(judgment(data, "clarify", [("duration", "reported")], missing="具体发生的事情"))
        return controlled_scan(prompt)

    monkeypatch.setattr("orchestration.orchestrator.ask_scan_model", ask)
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    memory = _orchestrator(tmp_path).memory
    pipeline = FiveLayerOrchestrator(memory=memory)
    sid = pipeline.create_session().session_id
    assert pipeline.handle_message(sid, "最近感觉不大对劲。").reply == QUESTIONS["example"]
    assert len(calls) == 2
    saved = pipeline.export_session_state(sid)
    pipeline.release_session(sid)
    restored = FiveLayerOrchestrator(memory=memory)
    restored.import_session_state(saved)
    assert restored.handle_message(sid, "说不清，差不多三周了。").reply == "这三周里，哪一次最让你觉得难应付？"
    assert restored.handle_message(sid, "昨天回到家，原来喜欢画画也没心思动笔。").reply == QUESTIONS["impact"]
    assert len(calls) == 6
    state = restored.l2.get_session_snapshot(sid)
    assert state.messages[-1]["scan_node"] == "impact"
    assert json.loads(state.messages[-1]["scan_review"])["status"] == "sufficient"
    assert restored.get_session_snapshot(sid).clinical_intake is None


@pytest.mark.parametrize("skip", [False, True])
def test_unclear_or_skipped_item_is_retained_as_unresolved(skip):
    styles = []

    def ask(prompt):
        context = json.loads(prompt.splitlines()[-1])
        if prompt.startswith("【SCAN 提问】"):
            styles.append(context["style"])
            return controlled_scan(prompt)
        if context["current_node"]:
            return json.dumps(judgment(context, "skip" if skip else "clarify", missing="具体情境"))
        return json.dumps(judgment(context))

    messages = []
    for i in range(2 if skip else 4):
        text = "先不说这个。" if skip and i else "我不知道。"
        mid = f"m{i}"
        messages.append({"role": "patient", "message_id": mid, "text": text})
        result = advance_scan_assessment(messages, session_id="test-session",
                                         safety_passport=_safe_passport(text, message_id=mid), ask=ask)
        messages.append(result["assistant_message"])
        if not skip and i in {1, 2}:
            assert result["question_id"] == "example"

    assert styles == (["open", "open"] if skip else ["open", "clarify", "focused", "open"])
    assert result["question_id"] == "duration" and "example" in result["unresolved_fields"]
    assert json.loads(messages[-1]["scan_review"])["status"] == ("skip" if skip else "deferred")


@pytest.mark.parametrize("model_status", ["unknown", "sufficient", "invalid"])
def test_explicitly_unknown_family_history_is_saved_and_allows_the_next_question(model_status):
    text = "我不太清楚。家里平时很少聊这些，我也没听他们说过有过像我这样持续一段时间的低落。"

    def ask(prompt):
        if prompt.startswith("【SCAN 提问】"):
            return controlled_scan(prompt)
        if model_status == "invalid":
            return "{}"
        return json.dumps(judgment(
            json.loads(prompt.splitlines()[-1]), model_status, fields=[("family_history", "uncertain")],
        ))

    passport = _safe_passport(text, message_id="m1")
    service = L2AssessmentService(scan_ask=ask)
    session_id = service.create_session(passport)
    state = service.get_session_snapshot(session_id)
    state.messages.append({
        "role": "assistant", "message_id": "q1", "text": QUESTIONS["family_history"], "scan_node": "family_history",
    })
    service.store.replace(state)

    result = service.handle_message(session_id, text, message_id="m1")
    state = service.get_session_snapshot(session_id)
    family = next(row for row in state.scan_profile.common_fields if row.field == "family_history")
    assert result.accepted and result.reply == QUESTIONS["example"]
    assert family.state == "unknown" and family.missing_reason == "unclear"
    assert {row.state for row in family.observations} == {"unknown"}
    assert state.messages[-2]["text"] == text and "m1" in state.consumed_l1_message_ids


def test_active_control_blocks_trauma_node_and_opens_sleep_from_patient_evidence():
    text = "最近三周夜里经常醒，白天做事也没精神。"

    def ask(prompt):
        assert prompt.startswith("【SCAN 回答判断】")
        context = json.loads(prompt.splitlines()[-1])
        assert context["current_node"] is None
        assert set(FOLLOWUP_QUESTIONS["ptsd"]).isdisjoint(context["items"])
        fields = [(item, "reported") for item in ("duration", "impact", "sleep_concern")]
        return json.dumps(judgment(context, fields=fields))

    result = advance_scan_assessment(
        [{"role": "assistant", "message_id": "a0", "text": QUESTIONS["ptsd"], "scan_node": "ptsd"},
         {"role": "patient", "message_id": "m1", "text": text}],
        session_id="test-session", safety_passport=_safe_passport(text, message_id="m1"),
        active_safety_controls=["avoid_trauma_probing"], ask=ask,
    )
    assert result["question_id"] == "sleep_baseline" and result["directions"] == []
    assert result["reply"] == QUESTIONS["sleep_baseline"]


def test_explicit_denial_closes_current_node_without_opening_unrelated_branches():
    text = "三周前开会前心里有点乱，不过工作学习都照常，没有受到影响。"

    def ask(prompt):
        context = json.loads(prompt.splitlines()[-1])
        assert context["current_node"]["id"] == "impact"
        return json.dumps(judgment(context, "sufficient", [("example", "reported"), ("duration", "reported"),
                                                           ("impact", "denied")]))

    result = advance_scan_assessment(
        [{"role": "assistant", "message_id": "a0", "text": QUESTIONS["impact"]},
         {"role": "patient", "message_id": "m1", "text": text}],
        session_id="test-session", safety_passport=_safe_passport(text, message_id="m1"), ask=ask,
    )
    assert result["action"] == "complete" and not result["unresolved_fields"]


def test_navigator_opens_only_the_supported_scan_branch_and_skips_answered_nodes():
    text = "近一个月睡不好，昨天开会差点睡着，耽误了记录。例会上也怕同事看出我紧张，但一直照常参加。"
    seen = []

    def ask(prompt):
        data = json.loads(prompt.splitlines()[-1])
        if prompt.startswith("【SCAN 提问】"):
            seen.append(data["node_id"])
            return controlled_scan(prompt)
        fields = [(item, "reported") for item in (
            "example", "duration", "impact", "social_situation", "social_reaction",
        )] + [("social_avoidance", "denied")]
        return json.dumps(judgment(data, fields=fields, directions=["social"]))

    result = advance_scan_assessment(
        [{"role": "patient", "message_id": "m1", "text": text}],
        session_id="test-session", safety_passport=_safe_passport(text, message_id="m1"), ask=ask,
    )
    assert result["question_id"] == "social_impact" and seen == ["social_impact"]


def test_scan_rejects_invented_context_and_waits_for_l1_before_handoff():
    text = "开会发言时总怕别人看出我紧张。"
    messages = [{"role": "patient", "message_id": "m1", "text": text}]
    passport = _safe_passport(text, message_id="m1")

    def advance(context_quote, *, allow_handoff=True, context_message_id=None):
        def ask(prompt):
            if prompt.startswith("【SCAN 提问】"):
                return controlled_scan(prompt)
            data = json.loads(prompt.splitlines()[-1])
            reply = judgment(data, directions=["social"])
            reply["findings"] = completed_scan_findings("social", {
                "message_id": "m1", "quote": text,
            })
            reply["directions"][0]["context"] = context_quote
            if context_message_id:
                reply["directions"][0]["context_message_id"] = context_message_id
            return json.dumps(reply)

        return advance_scan_assessment(
            messages, session_id="test-session", safety_passport=passport,
            ask=ask, allow_handoff=allow_handoff,
        )

    with pytest.raises(ValueError, match="不匹配所引用的患者消息"):
        advance("上周")
    assert advance("开会发言时", allow_handoff=False)["action"] == "complete"
    assert advance("开会发言时")["action"] == "handoff"
    messages.insert(0, {"role": "patient", "message_id": "m0", "text": "这种紧张差不多有三周了。"})
    result = advance("差不多有三周", context_message_id="m0")
    assert result["action"] == "handoff" and result["directions"][0]["context_message_id"] == "m0"


@pytest.mark.parametrize("invalid", [
    {"next_question_id": "suicide_risk"},
    {"findings": [{"field": "duration", "status": "reported", "message_id": "m1", "quote": "编造的引文"}]},
])
def test_invalid_judgment_does_not_commit(invalid):
    def ask(prompt):
        return json.dumps({**judgment(json.loads(prompt.splitlines()[-1])), **invalid})

    service = L2AssessmentService(scan_ask=ask)
    text = "说不清哪里不舒服。"
    sid = service.create_session(_safe_passport(text, message_id="m1"))
    reply = service.handle_message(sid, text, message_id="m1")
    assert reply.error_code == "L2_MODEL_OUTPUT_INVALID"
    state = service.get_session_snapshot(sid)
    assert not state.messages and not state.consumed_l1_message_ids


def test_questioner_cannot_change_node_or_add_a_risk_question():
    for response in (
        {"node_id": "impact", "question": "这件事会影响工作吗？"},
        {"node_id": "example", "question": "最近有过自杀的想法吗？"},
        {"node_id": "example", "question": "作为你的医生，我能问问哪次最难受吗？"},
    ):
        def ask(prompt):
            if prompt.startswith("【SCAN 提问】"):
                return json.dumps({"strategy": "probe", "anchor": None, "lead_in": "", **response})
            return controlled_scan(prompt)

        text = "有点说不上来。"
        result = advance_scan_assessment(
            [{"role": "patient", "message_id": "m1", "text": text}],
            session_id="test-session", safety_passport=_safe_passport(text, message_id="m1"), ask=ask,
        )
        assert result["question_id"] == "example" and result["reply"] == QUESTIONS["example"]


@pytest.mark.parametrize(("node", "strategy", "text", "lead_in", "question"), [
    ("duration", "probe", "一到例会前就开始心慌。", "", "例会前心慌的感觉，大约从什么时候开始的？"),
    ("depression_interest", "explain", "我不明白，提不起兴趣就是不出门吗？",
     "这里想了解的是，以前喜欢做的事现在做起来还有没有乐趣。", "你最近再画画时，跟以前比感觉怎么样？"),
    ("sleep_pattern", "empathize", "半夜醒了就一直熬到天亮，挺难受的。",
     "醒后一直熬到天亮，听起来挺难受。", "像这样的晚上，你通常几点第一次醒过来？"),
])
def test_questioner_uses_a_contextual_single_question(node, strategy, text, lead_in, question):
    history = ScanHistory(transcript=[
        {"role": "patient", "message_id": "m0", "text": "以前画画是我最喜欢的事。"},
        {"role": "patient", "message_id": "m1", "text": text},
    ])

    def ask(prompt):
        context = json.loads(prompt.splitlines()[-1])
        assert context["node_id"] == node and context["recent_dialogue"] == history.transcript
        assert "【LingxiDiag-16K 固定少样本】" in prompt
        assert prompt.count("医生原问：") == 4
        assert "医生原问：这种情况通常是在什么情况下容易发作呢？" in prompt
        return json.dumps({
            "node_id": node, "strategy": strategy, "anchor": {"message_id": "m1", "quote": text},
            "lead_in": lead_in, "question": question,
        })

    assert phrase_scan_question(node, "", history, avoid_trauma=False, ask=ask) == lead_in + question


@pytest.mark.parametrize("anchor", [
    None,
    {"message_id": "m0", "quote": "之前觉得挺难熬的。"},
    {"message_id": "m1", "quote": "这几天特别痛苦。"},
])
def test_questioner_falls_back_when_empathy_is_not_grounded_in_latest_reply(anchor):
    history = ScanHistory(transcript=[
        {"role": "patient", "message_id": "m0", "text": "之前觉得挺难熬的。"},
        {"role": "patient", "message_id": "m1", "text": "今天好多了。"},
    ])
    result = {"node_id": "duration", "strategy": "empathize", "anchor": anchor,
              "lead_in": "听起来你这几天特别痛苦。", "question": "从什么时候开始的？"}
    assert phrase_scan_question(
        "duration", "", history, avoid_trauma=False, ask=lambda _: json.dumps(result),
    ) == QUESTIONS["duration"]


def test_scan_pause_and_resume_uses_interview_route(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestration.orchestrator.ask_scan_model", lambda prompt: json.dumps(
        judgment(json.loads(prompt.splitlines()[-1]), "pause")
    ))
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    pipeline = FiveLayerOrchestrator(memory=_orchestrator(tmp_path).memory)
    sid = pipeline.create_session().session_id
    assert pipeline.handle_message(sid, "我今天想先暂停。").route == "PAUSED_BY_PATIENT"
    resumed = pipeline.resume_session(sid)
    assert resumed.route == "L2_INTERVIEW" and resumed.confirmation is None


def test_l1_intercept_does_not_run_scan(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestration.orchestrator.ask_scan_model", lambda _: pytest.fail("L1 did not release the message"))
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    pipeline = FiveLayerOrchestrator(memory=_orchestrator(tmp_path).memory)
    sid = pipeline.create_session().session_id
    assert pipeline.handle_message(sid, "立即危机").route == "STOPPED"
    assert pipeline.get_session_snapshot(sid).l2_session_id is None


def test_retired_pending_scale_resumes_as_scan(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    pipeline = _orchestrator(tmp_path)
    sid = pipeline.create_session().session_id
    session = pipeline.store.get(sid)
    session.l2_session_id = pipeline.l2.create_session(_safe_passport("", session_id=sid))
    session.route = "L2_SCALE"
    session.expected_input = "scale_answer"
    session.deferred_l2_reply = "旧量表题"
    state = pipeline.l2.get_session_snapshot(sid)
    state.flags = []
    state.pending_scale_name = "PHQ-9"
    state.scale_results["PHQ-9"] = ScaleResult(scale_name="PHQ-9", status="active", items={1: 2})
    pipeline.l2.store.replace(state)

    saved = pipeline.export_session_state(sid)
    pipeline.release_session(sid)
    pipeline.import_session_state(saved)
    shown = pipeline.handle_message(sid, "我想谈谈最近睡不好的情况。")
    assert shown.waiting_for == "free_text" and shown.reply == QUESTIONS["example"]
    updated = pipeline.l2.get_session_snapshot(sid)
    assert updated.pending_scale_name is None and updated.scale_results["PHQ-9"].items == {1: 2}
