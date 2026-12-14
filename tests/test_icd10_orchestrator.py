import json
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from icd10_tree import Session, build_catalog
from icd10_tree.transport import ICD10ModelUnavailable
from layers.layer2 import L2ExitGuard
from layers.layer2.llm import L2ModelUnavailable
from layers.layer2.scan_assessment import OTHER_CONCERNS_QUESTION
from layers.layer3.output_validator import L3OutputValidator
from layers.layer4.schemas.l3_report import DiagnosticReport, ICD10ClinicalReview
from layers.layer4.validation import L3ToL4Gate, L3ToL4ValidationError
from main import create_pipeline
from orchestration import icd10_followup
from tests.scan_test_double import completed_scan_findings, controlled_scan
from tests.test_top_level_orchestrator import _complete_l2, _orchestrator, _safe_passport
from web_api import create_app


PENDING = {
    "social.fear": ("在什么社交情境中害怕受到评价？", "我在例会上发言时很怕被别人看出紧张。"),
    "social.distress": ("这份恐惧给你带来多大困扰？", "我因此很痛苦，不敢参加需要发言的会议。"),
}


@pytest.mark.parametrize("empty_follow_up", [None, []])
def test_model_empty_followup_for_resolved_node(monkeypatch, empty_follow_up):
    catalog = build_catalog()
    tree = Session(catalog, entry_ids=["social"])
    text = "轮到我发言时，我很害怕被大家注意。"
    mid = tree.add_message(text)
    judgment = {
        "answer": "yes", "rationale": "明确描述了发言时受到关注的恐惧",
        "follow_up": empty_follow_up, "confidence": .8,
        "evidence": [{"message_id": mid, "quote": text}],
    }
    response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(judgment)}}]}
    monkeypatch.setattr("icd10_tree.transport.urlopen", lambda *args, **kwargs: BytesIO(json.dumps(response).encode()))

    node = catalog["nodes"]["entry.social"]
    judge = icd10_followup.APIJudge(api_key="fixture", base_url="https://example.com", model="fixture")
    result = judge(node, tree.state["profile"]["messages"])
    assert tree.decision(node["id"], result)["answer"] == "yes"


class ScriptedJudge:
    def __init__(self):
        self.calls = []
        self.profiles = []

    def __call__(self, node, messages, *, clinical_profile):
        self.profiles.append(clinical_profile)
        key = node["id"]
        self.calls.append(key)
        question, target = PENDING.get(key, ("", None))
        if target:
            match = next((m for m in messages if m["text"] == target), None)
            if match is None:
                return {"answer": "unknown", "rationale": "fixture", "follow_up": question, "evidence": [], "confidence": None}
        else:
            match = messages[0]
        answer = "no" if key.startswith("entry.") and key != "entry.social" else "yes"
        return {"answer": answer, "rationale": "fixture", "follow_up": "",
                "confidence": .63 if key == "social.distress" else .81,
                "evidence": [{"message_id": match["message_id"], "quote": match["text"]}]}


def start_session(monkeypatch, tmp_path, judge=None):
    judge = judge or ScriptedJudge()
    monkeypatch.setattr(icd10_followup, "APIJudge", lambda **config: judge)
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    orch = _orchestrator(tmp_path)
    sid = "icd10-e2e"
    orch.create_session(sid)
    assert _complete_l2(orch, sid).route == "AWAITING_PATIENT_CONFIRMATION"
    return orch, sid, judge


def test_terminal_entry_defaults_to_icd10():
    pipeline = create_pipeline()
    assert pipeline.icd10_tree_factory == pipeline._default_icd10_tree


def test_scan_completes_profile_before_l3_followup(monkeypatch, tmp_path):
    judge = ScriptedJudge()
    monkeypatch.setattr(icd10_followup, "APIJudge", lambda **config: judge)
    monkeypatch.setattr("layers.layer1.detector.llm_classify", lambda *_: {"llm_score": 1})
    orch = _orchestrator(tmp_path)
    app = create_app(orch)
    client = TestClient(app)
    started = client.post("/v1/session")
    assert started.status_code == 201
    sid = started.json()["session_id"]
    profile_url = f"/v1/session/{sid}/profile"
    review_url = f"/v1/session/{sid}/review"
    other_browser = TestClient(app)
    assert other_browser.get(profile_url).status_code == 404
    assert other_browser.post("/v1/session").status_code == 201
    assert other_browser.get(profile_url).status_code == 404
    initial_profile = client.get(profile_url).json()
    assert initial_profile["scan_profile"] is None
    assert initial_profile["common_field_order"]
    assert set(initial_profile["common_field_order"]) <= initial_profile["field_labels"].keys()

    def send(text: str) -> dict:
        response = client.post("/v1/message", json={"session_id": sid, "text": text})
        assert response.status_code == 200
        reply = response.json()
        assert reply["scale"] is None and reply["confirmation"] is None
        assert reply["input_disabled"] is False
        return reply

    assert started.json()["stage"] == "interview" and started.json()["scale"] is None
    example = "每次轮到我在会上发言，我都怕大家看到我发抖。平时工作还和原来一样。"
    skip_family_history = "家里的情况我不太清楚，这题先跳过吧。"

    def ask(prompt):
        if prompt.startswith("【SCAN 提问】"):
            return controlled_scan(prompt)
        data = json.loads(prompt.splitlines()[-1])
        latest = data["transcript"][-1]
        if latest["text"] == skip_family_history:
            assert data["current_node"]["id"] == "family_history"
            return json.dumps({
                "answer": {"status": "skip", "quote": skip_family_history, "missing": ""},
                "directions": [], "findings": [],
            })
        if latest["text"] != example:
            return controlled_scan(prompt)
        event = {"message_id": latest["message_id"], "quote": "每次轮到我在会上发言，我都怕大家看到我发抖",
                 "context": "在会上发言"}
        return json.dumps({
            "answer": {"status": "sufficient", "quote": event["quote"], "missing": ""},
            "directions": [{"id": "social", **event}],
            "findings": [
                *completed_scan_findings(
                    "social", event, except_fields={"family_history", "duration", "social_body", "impact_work_study"},
                ),
                {"field": "impact_work_study", "status": "denied", "message_id": latest["message_id"],
                 "quote": "平时工作还和原来一样"},
            ],
        })

    orch.l2.scan_ask = ask
    assert send("我最近觉得很紧张。")["stage"] == "interview"
    first_profile = client.get(profile_url)
    assert first_profile.headers["cache-control"] == "no-store"
    assert first_profile.json()["scan_profile"]["common_fields"] and not first_profile.json()["can_submit"]
    first_fields = [item["field"] for item in first_profile.json()["scan_profile"]["common_fields"]]
    assert first_fields[:len(initial_profile["common_field_order"])] == initial_profile["common_field_order"]
    assert not judge.calls
    outcome = send(example)
    assert outcome["stage"] == "interview" and not judge.calls
    before_handoff = orch.l2.build_clinical_intake(sid)
    assert before_handoff.scan_profile.ready_branches == ["social"]
    assert before_handoff.missing_dimensions == ["family_history", "duration", "social_body"]
    assert L2ExitGuard().verify(before_handoff)["status"] == "fail"
    assert send(skip_family_history)["stage"] == "interview" and not judge.calls
    duration_reply = "这种紧张大概已经持续三个月了。"
    assert send(duration_reply)["stage"] == "interview" and not judge.calls
    physical_reply = "发言的时候我手抖，心跳也快。"
    outcome = send(physical_reply)
    assert outcome["stage"] == "follow_up" and outcome["reply"] == PENDING["social.fear"][0]
    snapshot = client.get(f"/v1/session/{sid}")
    assert snapshot.status_code == 200
    assert snapshot.json()["status"] == outcome
    assert snapshot.json()["messages"][-2:] == [
        {"role": "patient", "text": physical_reply},
        {"role": "system", "text": PENDING["social.fear"][0]},
    ]
    follow_up_profile = client.get(profile_url).json()
    direction = follow_up_profile["scan_profile"]["directions"][0]
    assert direction["branch"] == "social"
    quote_id = direction["evidence"][0]["evidence_id"]
    evidence = {item["evidence_id"]: item["quote"] for item in follow_up_profile["evidence_nodes"]}
    assert evidence[quote_id] in example
    assert follow_up_profile["follow_up_tasks"][0]["status"] == "pending"
    intake = orch.get_session_snapshot(sid).clinical_intake
    assert follow_up_profile["scan_profile"] == intake.scan_profile.model_dump(mode="json")
    assert follow_up_profile["follow_up_tasks"] == [task.model_dump(mode="json") for task in intake.follow_up_tasks]
    assert intake.scan_profile.ready_branches == ["social"]
    assert L2ExitGuard().verify(intake)["status"] == "pass"
    assert not intake.scale_results and intake.patient_confirmation == "not_requested"
    common = {field.field: field for field in intake.scan_profile.common_fields}
    assert common["family_history"].state == "unknown" and common["family_history"].missing_reason == "skipped"
    assert common["duration"].state == "present"
    assert common["impact_work_study"].state == "absent" and common["impact"].state == "present"
    social = {field.field: field for field in intake.scan_profile.directions[0].fields}
    assert social["social_body"].state == "present"
    assert "mania_history" not in social
    assert [key for key in judge.calls if key.startswith("entry.")] == ["entry.social"]

    bad = intake.model_copy(deep=True)
    bad.scan_profile.directions[0].evidence[0].evidence_id = "nonexistent"
    assert L2ExitGuard().verify(bad)["status"] == "fail"

    assert orch.l2_to_l3.serialize_profile(intake)["scan_profile"]["directions"][0]["branch"] == "social"
    saved = orch.export_session_state(sid)
    orch.release_session(sid)
    invalid_judgments = ["social.distress", "social.distress"]

    def judge_with_invalid_outputs(node, messages, *, clinical_profile):
        judgment = judge(node, messages, clinical_profile=clinical_profile)
        if invalid_judgments and node["id"] == invalid_judgments[0]:
            invalid_judgments.pop(0)
            return {**judgment, "follow_up": None}
        return judgment

    monkeypatch.setattr(icd10_followup, "APIJudge", lambda **config: judge_with_invalid_outputs)
    orch.import_session_state(saved)

    rejected = send(PENDING["social.fear"][1])
    assert not invalid_judgments
    assert rejected["stage"] == "follow_up" and rejected["message_accepted"] is False
    assert PENDING["social.fear"][0] in rejected["reply"]
    assert orch.export_session_state(sid)["icd10"] == saved["icd10"]
    after_failure = client.get(profile_url).json()
    assert after_failure["follow_up_tasks"] == follow_up_profile["follow_up_tasks"]
    assert after_failure["evidence_nodes"] == follow_up_profile["evidence_nodes"]
    messages = client.get(f"/v1/session/{sid}").json()["messages"]
    assert not any(message["text"] == PENDING["social.fear"][1] for message in messages)

    invalid_judgments.append("social.distress")
    assert send(PENDING["social.fear"][1])["reply"] == PENDING["social.distress"][0]
    assert not invalid_judgments
    final = send(PENDING["social.distress"][1])
    assert final["stage"] == "review"
    refreshed = orch.get_session_snapshot(sid).clinical_intake
    assert L2ExitGuard().verify(refreshed)["status"] == "pass"
    assert {"answered"} == {task.status for task in refreshed.follow_up_tasks}
    report = orch.get_session_snapshot(sid).l3_raw["model_result"]
    assert [candidate["code"] for candidate in report["candidates"]] == ["F40.1"]
    profile = client.get(profile_url).json()
    assert profile["can_submit"] and profile["tree_status"] == "completed"
    task = profile["follow_up_tasks"][0]
    evidence = {item["evidence_id"]: item["quote"] for item in profile["evidence_nodes"]}
    assert [evidence[evidence_id] for evidence_id in task["answer_evidence_refs"]] == [PENDING["social.fear"][1]]
    candidate = next(row for row in profile["candidates"] if row["code"] == "F40.1")
    assert candidate["supported"] and any(check["page"] and check["quotes"] for check in candidate["criteria"])
    review = review_for(profile["tree_session_id"]).model_dump(mode="json")
    body = {"review": review, "snapshot_updated_at": profile["updated_at"]}
    assert TestClient(app).post(review_url, json=body).status_code == 404
    assert other_browser.post(review_url, json=body).status_code == 404
    assert client.post(review_url, json={**body, "snapshot_updated_at": "stale"}).status_code == 409
    approved = client.post(review_url, json=body)
    assert approved.status_code == 200 and approved.json()["stage"] == "treatment"
    assert client.get(f"/v1/session/{sid}").json()["messages"][-1]["text"] == approved.json()["reply"]
    completed = client.get(profile_url).json()
    assert completed["review"]["primary_code"] == "F40.1" and not completed["can_submit"]


def test_scan_handoff_keeps_unverified_l1_symptom_unknown_without_asking_again(monkeypatch, tmp_path):
    called = []

    def judge(node, messages, *, clinical_profile):
        key = node["id"]
        called.append(key)
        if key == "depression.additional_3":
            return {"answer": "unknown", "rationale": "fixture", "confidence": None,
                    "evidence": [], "follow_up": "模型生成的风险相关追问"}
        negative = {"depression.core_3", "depression.recurrent"}
        negative.update(f"depression.additional_{index}" for index in (2, 4, 5, 6, 7))
        return {"answer": "no" if key in negative else "yes", "rationale": "fixture",
                "confidence": .8, "follow_up": "",
                "evidence": [{"message_id": messages[0]["message_id"], "quote": messages[0]["text"]}]}

    def scan(prompt):
        data = json.loads(prompt.splitlines()[-1])
        latest = data["transcript"][-1]
        return json.dumps({
            "answer": {"status": "not_asked", "quote": latest["text"], "missing": ""},
            "directions": [{"id": "depression", "message_id": latest["message_id"],
                            "quote": latest["text"], "context": "最近三周"}],
            "findings": completed_scan_findings("depression", {
                "message_id": latest["message_id"], "quote": latest["text"],
            }),
        })

    monkeypatch.setattr(icd10_followup, "APIJudge", lambda **config: judge)
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    orch = _orchestrator(tmp_path)
    orch.l2.scan_ask = scan
    sid = orch.create_session("scan-depression").session_id
    result = orch.handle_message(sid, "最近三周一直心情低落，以前爱看的剧现在看着也没意思。")
    assert result.route == "MANUAL_REVIEW"
    assert "depression.additional_3" in called
    snapshot = orch.get_session_snapshot(sid)
    assert not snapshot.clinical_intake.follow_up_tasks
    tree = snapshot.l3_raw["model_result"]
    assert not tree["candidates"]
    assert tree["handoff"]["status"] == "incomplete"
    assert any(row["answer"] == "unknown" and "depression.additional_3" in row["missing_nodes"]
               for row in tree["other_outcomes"])


def test_scan_start_failure_can_retry_from_same_profile(monkeypatch, tmp_path):
    text = "开会发言的时候我很怕同事看到我在发抖。"
    judge = ScriptedJudge()
    calls = []

    def flaky_judge(node, messages, *, clinical_profile):
        key = node["id"]
        calls.append(key)
        result = judge(node, messages, clinical_profile=clinical_profile)
        if key == "entry.social" and calls.count(key) == 1:
            return {**result, "evidence": [{"message_id": messages[0]["message_id"], "quote": "未出现的引文"}]}
        if key == "social.fear" and calls.count(key) == 1:
            raise RuntimeError("model temporarily unavailable")
        return result

    def scan(prompt):
        data = json.loads(prompt.splitlines()[-1])
        evidence = {"message_id": data["transcript"][-1]["message_id"], "quote": text}
        return json.dumps({
            "answer": {"status": "not_asked", "quote": text, "missing": ""},
            "directions": [{"id": "social", "context": "开会发言的时候", **evidence}],
            "findings": completed_scan_findings("social", evidence),
        })

    monkeypatch.setattr(icd10_followup, "APIJudge", lambda **config: flaky_judge)
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    orch = _orchestrator(tmp_path)
    orch.l2.scan_ask = scan
    app = create_app(orch)
    client = TestClient(app)
    sid = client.post("/v1/session").json()["session_id"]
    failed = client.post("/v1/message", json={"session_id": sid, "text": text}).json()
    assert failed["stage"] == "diagnosis_retry" and failed["input_disabled"]
    assert failed.get("message_accepted", True)
    assert calls == ["entry.social", "entry.social", "social.fear"]
    saved = orch.export_session_state(sid)
    assert list(json.loads(saved["icd10"])["state"]["decisions"]) == ["entry.social"]
    orch.release_session(sid)
    orch.import_session_state(saved)

    resume_url = f"/v1/session/{sid}/resume"
    assert TestClient(app).post(resume_url).status_code == 404
    retried = client.post(resume_url).json()
    assert retried["stage"] == "follow_up" and retried["reply"] == PENDING["social.fear"][0]
    assert calls == ["entry.social", "entry.social", "social.fear", "social.fear"]
    saved_messages = client.get(f"/v1/session/{sid}").json()["messages"]
    assert [m["text"] for m in saved_messages if m["role"] == "patient"] == [text]


def test_scan_confirms_required_depression_evidence_before_classification(monkeypatch, tmp_path):
    initial = "周六和朋友打球时，我心情很低落，也没有以前的兴趣了。"
    duration = "这些变化已经持续了三个星期。"
    history = "以前没有过这样的时期，这次是第一次。"
    pending = {
        "depression.duration": (duration, "这种变化持续了多久？"),
        "depression.recurrent": (history, "以前有过类似持续一段时间的情况吗？"),
    }
    positive = {
        "entry.depression", "depression.duration", "depression.no_mania", "depression.cause",
        "depression.core_1", "depression.core_2", "depression.additional_1",
        "depression.additional_4",
    }
    calls = []

    def judge(node, messages, *, clinical_profile):
        key = node["id"]
        calls.append(key)
        source = messages[0]
        if key in pending:
            answer, question = pending[key]
            source = next((msg for msg in messages if msg["text"] == answer), None)
            if source is None:
                return {"answer": "unknown", "rationale": "fixture", "follow_up": question,
                        "confidence": None, "evidence": []}
        return {"answer": "yes" if key in positive else "no", "rationale": "fixture",
                "follow_up": "", "confidence": .8,
                "evidence": [{"message_id": source["message_id"], "quote": source["text"]}]}

    def scan(prompt):
        message = json.loads(prompt.splitlines()[-1])["transcript"][-1]
        return json.dumps({
            "answer": {"status": "not_asked", "quote": "", "missing": ""},
            "directions": [{"id": "depression", "message_id": message["message_id"],
                            "quote": initial, "context": "周六和朋友打球时"}],
            "findings": completed_scan_findings("depression", {
                "message_id": message["message_id"], "quote": initial,
            }),
        })

    monkeypatch.setattr(icd10_followup, "APIJudge", lambda **config: judge)
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    orch = _orchestrator(tmp_path)
    orch.l2.scan_ask = scan
    sid = orch.create_session("depression-handoff").session_id
    first = orch.handle_message(sid, initial)
    tree = orch.get_session_snapshot(sid).l3_raw["model_result"]
    assert first.reply == pending["depression.duration"][1]
    assert tree["handoff"]["status"] == "checking"
    assert tree["pending"]["stage"] == "handoff_criterion"
    assert not tree["candidates"]
    assert "depression.recurrent" not in calls

    saved = orch.export_session_state(sid)
    orch.release_session(sid)
    orch.import_session_state(saved)
    second = orch.handle_message(sid, duration)
    tree = orch.get_session_snapshot(sid).l3_raw["model_result"]
    assert second.reply == pending["depression.recurrent"][1]
    assert tree["handoff"]["eligible_entries"] == ["depression"]
    assert tree["pending"]["stage"] == "criterion"

    final = orch.handle_message(sid, history)
    tree = orch.get_session_snapshot(sid).l3_raw["model_result"]
    assert final.route == "MANUAL_REVIEW"
    assert [candidate["code"] for candidate in tree["candidates"]] == ["F32.0"]
    assert calls.count("depression.duration") == 2
    assert calls.count("depression.no_mania") == 1
    assert calls.count("depression.cause") == 1


@pytest.mark.parametrize("transition", ["generated", "unmatched_quote", "model_unavailable"])
def test_failed_required_criterion_returns_to_scan_for_another_direction(monkeypatch, tmp_path, transition):
    social_text = "上周开会时，我很怕同事看出我在发抖。"
    no_insight = "我觉得当时紧张得有道理。"
    mood_text = "过去三周，我每天情绪低落，对平时喜欢的事情也没兴趣。"
    insight_question = "你觉得当时的害怕程度超出了那种场合通常会有的反应吗？"
    mood_question = "这段时间里，你低落的时候通常会持续多久？"
    transition_lead_in = "那次开会既紧张又担心被同事看出来，确实不好应付"
    transition_question = "除了会议上的经历，还有什么情况是你想聊一聊的？"
    entry_calls = []

    def judge(node, messages, *, clinical_profile):
        key = node["id"]
        if key.startswith("entry."):
            entry_calls.append(key)
        answer = next((message for message in messages if message["text"] == no_insight), None)
        if (key == "social.insight" and answer is None) or key == "entry.depression":
            return {
                "answer": "unknown", "rationale": "fixture", "confidence": None, "evidence": [],
                "follow_up": insight_question if key == "social.insight" else mood_question,
            }
        source = answer if key == "social.insight" else messages[0]
        return {
            "answer": "no" if key == "social.insight" else "yes", "rationale": "fixture",
            "confidence": .8, "follow_up": "",
            "evidence": [{"message_id": source["message_id"], "quote": source["text"]}],
        }

    def scan(prompt):
        if prompt.startswith("【SCAN 提问】"):
            return controlled_scan(prompt)
        data = json.loads(prompt.splitlines()[-1])
        if prompt.startswith("【SCAN 转回访谈】"):
            recent = data["recent_dialogue"]
            assert [row["text"] for row in recent[-2:]] == [insight_question, no_insight]
            original = next(row for row in recent if row["text"] == social_text)
            if transition == "model_unavailable":
                raise L2ModelUnavailable
            return json.dumps({
                "anchor": {
                    "message_id": original["message_id"],
                    "quote": "我很怕同事看出我在发抖" if transition == "generated" else "未在患者原话中",
                },
                "lead_in": transition_lead_in,
                "question": transition_question,
            })
        messages = {row["text"]: row["message_id"] for row in data["transcript"]}
        directions = [{
            "id": "social", "message_id": messages[social_text], "quote": social_text, "context": "上周开会时",
        }]
        current = data["current_node"]
        if no_insight in messages:
            assert data["previously_checked_directions"] == ["social"]
            assert insight_question in messages
        if mood_text in messages:
            directions.append({
                "id": "depression", "message_id": messages[mood_text], "quote": mood_text, "context": "过去三周",
            })
        findings = completed_scan_findings("social", {"message_id": messages[social_text], "quote": social_text})
        if mood_text in messages:
            findings.extend(completed_scan_findings("depression", {"message_id": messages[mood_text], "quote": mood_text}))
        return json.dumps({
            "answer": {
                "status": "clarify" if current else "not_asked",
                "quote": "", "missing": "请说一个具体例子" if current else "",
            },
            "directions": directions,
            "findings": findings,
        })

    monkeypatch.setattr(icd10_followup, "APIJudge", lambda **config: judge)
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    orch = _orchestrator(tmp_path)
    orch.l2.scan_ask = scan
    client = TestClient(create_app(orch))
    sid = client.post("/v1/session").json()["session_id"]

    def send(text):
        response = client.post("/v1/message", json={"session_id": sid, "text": text})
        assert response.status_code == 200
        return response.json()

    assert send(social_text)["reply"] == insight_question
    resumed = send(no_insight)
    assert resumed["stage"] == "interview" and not resumed["input_disabled"]
    assert resumed["reply"] == (
        f"{transition_lead_in}。{transition_question}" if transition == "generated" else OTHER_CONCERNS_QUESTION
    )
    snapshot = orch.get_session_snapshot(sid)
    assert snapshot.l3_raw["model_result"]["other_outcomes"][0]["answer"] == "no"
    assert snapshot.l3_raw["model_result"]["handoff"]["rejected_entries"] == ["social"]
    assert snapshot.clinical_intake.follow_up_tasks[0].status == "answered"
    assert snapshot.clinical_intake.information_sufficiency == "insufficient"
    assert L2ExitGuard().verify(snapshot.clinical_intake)["status"] == "fail"
    saved = orch.export_session_state(sid)
    orch.release_session(sid)
    orch.import_session_state(saved)

    assert send("主要还是工作上累。")["stage"] == "interview"
    assert entry_calls == ["entry.social"]
    next_followup = send(mood_text)
    assert next_followup["stage"] == "follow_up" and next_followup["reply"] == mood_question
    assert entry_calls == ["entry.social", "entry.depression"]
    snapshot = orch.get_session_snapshot(sid)
    assert snapshot.l3_raw["model_result"]["entry_scope"] == ["depression"]
    assert {item.branch for item in snapshot.clinical_intake.scan_profile.directions} == {"social", "depression"}
    assert [task.status for task in snapshot.clinical_intake.follow_up_tasks] == ["answered", "pending"]


def test_icd10_followups_reuse_original_message_ids_and_route_candidate_to_review(monkeypatch, tmp_path):
    orch, sid, judge = start_session(monkeypatch, tmp_path)
    first = orch.confirm_patient_profile(sid, "continue")
    assert first.route == "RETURN_TO_L2" and first.reply == PENDING["social.fear"][0]
    screens = [key for key in judge.calls if key.startswith("entry.")]
    assert len(screens) == len(set(screens)) == 6
    assert set(screens) == {"entry.gad", "entry.panic", "entry.social", "entry.depression", "entry.ocd", "entry.ptsd"}
    assert judge.calls[:len(screens)] == screens
    intake = judge.profiles[0]
    assert intake["patient_confirmation"] == "confirmed"
    assert intake["information_sufficiency"] == "sufficient"
    assert intake["key_symptoms_extracted"] and intake["evidence_nodes"]
    assert intake["diagnostic_context"]["functional_impairment"]
    assert intake["scale_results"]["PHQ-9"]["items"]
    assert orch.get_session_snapshot(sid).l3_raw["model_result"]["standard"] == "WHO ICD-10"

    second = orch.handle_message(sid, PENDING["social.fear"][1])
    assert second.route == "RETURN_TO_L2" and second.reply == PENDING["social.distress"][0]
    assert any(node["quote"] == PENDING["social.fear"][1] for node in judge.profiles[-1]["evidence_nodes"])
    final = orch.handle_message(sid, PENDING["social.distress"][1])
    assert final.route == "MANUAL_REVIEW"

    state = orch.l2.get_session_snapshot(sid)
    snapshot = orch.get_session_snapshot(sid)
    assert snapshot.diagnostic_report is None
    result = snapshot.l3_raw["model_result"]
    assert result["status"] == "completed"
    assert result["standard"] == "WHO ICD-10"
    assert result["comparison"]["status"] == "not_implemented"
    assert [candidate["code"] for candidate in result["candidates"]] == ["F40.1"]
    assert result["candidates"][0]["confidence"] == .63
    path = {node["node_id"]: node for node in result["candidates"][0]["path"]}
    for node_id, (_, text) in PENDING.items():
        task = next(t for t in state.follow_up_tasks if t.node_id == node_id)
        assert task.status == "answered" and task.answer_evidence_refs
        evidence = next(e for e in state.evidence_nodes if e.evidence_id in task.answer_evidence_refs)
        assert path[node_id]["evidence"][0]["quote"] == evidence.quote == text
        assert path[node_id]["evidence"][0]["message_id"] == evidence.message_id
        assert path[node_id]["source"]["document_id"] == "WHO_DCR10_1993"


def test_transport_failure_preserves_the_answer_and_resumes_without_rejudging_history(monkeypatch, tmp_path):
    judge = ScriptedJudge()
    calls = []

    def unavailable_once(node, messages, *, clinical_profile):
        key = node["id"]
        calls.append(key)
        if key == "social.distress" and calls.count(key) == 1:
            raise ICD10ModelUnavailable("fixture timeout")
        return judge(node, messages, clinical_profile=clinical_profile)

    orch, sid, _ = start_session(monkeypatch, tmp_path, unavailable_once)
    assert orch.confirm_patient_profile(sid, "continue").reply == PENDING["social.fear"][0]
    text = PENDING["social.fear"][1]
    result = orch.handle_message(sid, text)
    assert result.route == "L3_PROCESSING" and "回答已保存" in result.reply
    saved = orch.export_session_state(sid)
    tree = json.loads(saved["icd10"])
    assert tree["interrupted_task_id"] == "icd10:social.fear"
    assert tree["state"]["decisions"]["social.fear"]["answer"] == "yes"
    orch.release_session(sid)
    orch.import_session_state(saved)

    resumed = orch.resume_session(sid)
    assert resumed.route == "RETURN_TO_L2" and resumed.reply == PENDING["social.distress"][0]
    assert calls.count("social.fear") == 2
    profile = orch.get_session_snapshot(sid).clinical_intake
    assert [task.status for task in profile.follow_up_tasks] == ["answered", "pending"]
    assert len(profile.follow_up_tasks[0].answer_evidence_refs) == 1
    assert sum(row["text"] == text for row in orch.recent_patient_conversation(sid, limit=100)) == 1


def test_icd10_rephrases_twice_before_escalating_unresolved_node(monkeypatch, tmp_path):
    scripted = ScriptedJudge()
    contexts = []

    def judge(node, messages, *, clinical_profile):
        if node["id"] == "social.fear":
            contexts.append(node.get("prior_follow_ups", []))
        return scripted(node, messages, clinical_profile=clinical_profile)

    orch, sid, _ = start_session(monkeypatch, tmp_path, judge=judge)
    first = orch.confirm_patient_profile(sid, "continue")
    assert first.route == "RETURN_TO_L2"
    second = orch.handle_message(sid, "我记不清了。")
    assert second.route == "RETURN_TO_L2" and second.reply != first.reply
    snapshot = orch.export_session_state(sid)
    orch.release_session(sid)
    orch.import_session_state(snapshot)
    third = orch.handle_message(sid, "我只记得那时很紧张。")
    assert third.route == "RETURN_TO_L2" and third.reply not in {first.reply, second.reply}
    assert orch.handle_message(sid, "剩下的细节实在想不起来了。").route == "MANUAL_REVIEW"
    result = orch.get_session_snapshot(sid).l3_raw["model_result"]
    assert result["status"] == "unresolved" and result["pending"]["node_id"] == "social.fear"
    assert result["pending"]["answered_attempts"] == result["pending"]["max_attempts"] == 3
    assert result["pending"]["question"] == third.reply
    assert not result["candidates"]
    task, = [t for t in orch.l2.get_session_snapshot(sid).follow_up_tasks if t.node_id == "social.fear"]
    assert task.status == "unresolved" and len(task.answer_evidence_refs) == 3
    assert contexts[-1] == [
        {"question": first.reply, "answer": "我记不清了。"},
        {"question": second.reply, "answer": "我只记得那时很紧张。"},
        {"question": third.reply, "answer": "剩下的细节实在想不起来了。"},
    ]


def test_icd10_respects_discomfort_without_using_remaining_follow_ups(monkeypatch, tmp_path):
    orch, sid, judge = start_session(monkeypatch, tmp_path)
    assert orch.confirm_patient_profile(sid, "continue").route == "RETURN_TO_L2"
    previous = len(judge.calls)
    outcome = orch.handle_message(sid, "这个问题让我有点不舒服，我想先停一下。")
    assert outcome.route == "MANUAL_REVIEW"
    assert len(judge.calls) == previous
    result = orch.get_session_snapshot(sid).l3_raw["model_result"]
    assert result["status"] == "patient_declined_or_paused"
    assert result["pending"]["answered_attempts"] == 1
    task, = [t for t in orch.l2.get_session_snapshot(sid).follow_up_tasks if t.node_id == "social.fear"]
    assert task.status == "unresolved" and len(task.answer_evidence_refs) == 1


def test_l1_crisis_stops_before_icd10_receives_followup(monkeypatch, tmp_path):
    orch, sid, judge = start_session(monkeypatch, tmp_path)
    assert orch.confirm_patient_profile(sid, "continue").route == "RETURN_TO_L2"
    previous = len(judge.calls)
    assert orch.handle_message(sid, "立即危机").route == "STOPPED"
    assert len(judge.calls) == previous
    assert not any(m.get("text") == "立即危机" for m in orch.l2.get_session_snapshot(sid).messages)



def review_for(tree_id, **updates):
    return ICD10ClinicalReview.model_validate({
        "tree_session_id": tree_id,
        "reviewer_id": "fixture-reviewer",
        "primary_code": "F40.1",
        "rationale": "受控工程测试复核",
        "severity_level": 1,
        "therapy": {
            "primary": "CBT",
            "strategy_adjustments": {"severity_band": "mild", "instructions": ["核对患者希望改善的目标。"]},
        },
        **updates,
    })


def test_icd10_review_issues_validated_report_and_opens_l4(monkeypatch, tmp_path):
    orch, sid, _ = start_session(monkeypatch, tmp_path)
    orch.confirm_patient_profile(sid, "continue")
    for _, text in PENDING.values():
        result = orch.handle_message(sid, text)
    assert result.route == "MANUAL_REVIEW"
    raw_result = orch.get_session_snapshot(sid).l3_raw["model_result"]

    with pytest.raises(ValueError, match="对应本会话"):
        orch.submit_icd10_review(sid, review_for("stale-tree-id"))
    with pytest.raises(ValueError, match="有依据的候选"):
        orch.submit_icd10_review(sid, review_for(raw_result["session_id"], primary_code="D013"))

    review = review_for(raw_result["session_id"])
    plan = review.therapy
    planning_inputs = []

    def plan_session(prompt, **kwargs):
        planning_inputs.append(json.loads(prompt.split("输入数据：\n", 1)[1]))
        return plan.model_dump_json()

    monkeypatch.setattr("layers.layer4.planning.turn_planner.ask_llm", plan_session)
    assert orch.submit_icd10_review(sid, review.model_copy(update={"therapy": None})).route == "L4"
    report = orch.get_session_snapshot(sid).diagnostic_report
    assert report.diagnostic_standard == "WHO ICD-10"
    assert report.diagnosis.primary.disorder == "F40.1"
    assert report.candidate_confidence == report.diagnosis.primary.confidence == .63
    assert report.verifier_score is None
    assert report.l3_validation.policy_version == "L3_OUTPUT_ICD10_V2"
    assert report.icd10_review.therapy is None
    assert not report.instructions and not report.recommended_therapy.primary
    assert len(planning_inputs) == 1
    assert planning_inputs[0]["diagnosis"]["primary"]["disorder"] == "F40.1"
    assert planning_inputs[0]["profile"]
    assert orch.get_session_snapshot(sid).l4_treatment_plan == plan
    assert {"V3-ICD10-CLINICAL-REVIEW", "V3-CANDIDATE-CONFIDENCE", "V3-CRITERIA-EVIDENCE"} <= {
        check.rule_id for check in report.l3_validation.checks if check.status == "pass"
    }
    assert any(node.calculation for node in report.diagnosis.primary.criteria_evidence)
    assert L3ToL4Gate().validate(report)["passed"]
    assert orch.l4.store.get(sid).anchor.primary_label == report.diagnosis.primary.label
    assert orch.handle_message(sid, "我想先谈谈工作中遇到的困难。").route == "L4"

    tampered = report.model_dump(mode="json")
    tampered["diagnosis"]["primary"]["criteria_evidence"][0]["evidence"][0]["quote"] = "未记录的引文"
    assert not L3ToL4Gate().validate(DiagnosticReport.model_validate(tampered))["passed"]
    receipt = L3OutputValidator().validate(tampered, icd10_result=raw_result)
    assert any(c["rule_id"] == "V3-CRITERIA-EVIDENCE" and c["status"] == "fail" for c in receipt["checks"])


def test_panic_episode_evidence_survives_follow_up_and_review(monkeypatch, tmp_path):
    attack = "周一突然心悸、出汗、呼吸困难和胸痛，几分钟达到高峰。"
    duration = "周一那次持续了十分钟。"

    def judge(node, messages, *, clinical_profile):
        key = node["id"]
        if key == "panic.episode_groups":
            refs = [{"message_id": m["message_id"], "quote": m["text"]}
                    for m in messages if m["text"] in {attack, duration}]
            return {"episodes": [{"evidence": refs}] if refs else [], "complete": False}
        texts = {m["text"] for m in messages}
        if key == "panic.peak" and duration not in texts:
            return {"answer": "unknown", "rationale": "fixture", "follow_up": "周一那次持续了多久？",
                    "evidence": [], "confidence": None}
        positive = not key.startswith("entry.") or key == "entry.panic"
        if key.startswith("panic.symptom_"):
            positive = int(key.rsplit("_", 1)[1]) in {1, 2, 5, 7}
            assert attack in texts and texts <= {attack, duration}
        return {"answer": "yes" if positive else "no", "rationale": "fixture", "follow_up": "",
                "confidence": .81, "evidence": [{"message_id": messages[0]["message_id"],
                                                  "quote": messages[0]["text"]}]}

    orch, sid, _ = start_session(monkeypatch, tmp_path, judge)
    assert orch.confirm_patient_profile(sid, "continue").route == "RETURN_TO_L2"
    assert orch.handle_message(sid, attack).reply == "周一那次持续了多久？"
    assert orch.handle_message(sid, duration).route == "MANUAL_REVIEW"
    result = orch.get_session_snapshot(sid).l3_raw["model_result"]
    review = review_for(result["session_id"], primary_code="F41.0")
    assert orch.submit_icd10_review(sid, review).route == "L4"
    report = orch.get_session_snapshot(sid).diagnostic_report
    criteria = {node.node_id: node for node in report.diagnosis.primary.criteria_evidence}
    assert criteria["panic.same_episode"].calculation["matched_episode_id"] == 1
    assert criteria["panic.symptom_1"].source["clause"] == "B(4)(a)"


def test_diagnosis_and_treatment_gates_reject_low_support_and_unsupported_plan(monkeypatch, tmp_path):
    orch, sid, _ = start_session(monkeypatch, tmp_path)
    orch.confirm_patient_profile(sid, "continue")
    for _, text in PENDING.values():
        orch.handle_message(sid, text)
    tree = orch.store.get(sid).l3_raw["model_result"]
    review = review_for(tree["session_id"], therapy={"primary": "UNSUPPORTED"})
    with pytest.raises(ValueError, match="L4.*基础疗法"):
        orch.submit_icd10_review(sid, review)
    tree["candidates"][0]["confidence"] = .49
    with pytest.raises(L3ToL4ValidationError, match="V3-CANDIDATE-CONFIDENCE"):
        orch.submit_icd10_review(sid, review_for(tree["session_id"]))
    session = orch.get_session_snapshot(sid)
    assert session.route == "MANUAL_REVIEW" and session.l4_session_id is None
