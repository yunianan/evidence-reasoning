import sqlite3

import pytest
from fakeredis import FakeRedis
from fastapi.testclient import TestClient

from layers.layer1.models import BSSAExtraction
from layers.layer1.detector import safety_detect
from orchestration.redis_memory import RedisSessionMemory
from tests.test_orchestrator_memory import RecordingSCAN, _orchestrator
from tests.test_top_level_orchestrator import _safe_passport
from web_api import create_app


def setup_referral(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "orchestration.orchestrator.safety_detect",
        lambda text, **binding: (
            _safe_passport(text, **binding)
            if text.startswith("最近三周") else safety_detect(text, **binding)
        ),
    )
    monkeypatch.setattr(
        "layers.layer1.detector.llm_classify",
        lambda text, *_: {"llm_score": 2 if text == "测试风险信号" else 1},
    )
    monkeypatch.setattr(
        "layers.layer1.service.generate_support",
        lambda **_: ("测试支持回应，请先联系专业帮助并确保身边有人陪伴。", "fixture"),
    )
    monkeypatch.setattr(
        "layers.layer1.service.interview_bssa",
        lambda *_, **__: BSSAExtraction(
            refused_fields=["current_ideation"],
            next_question_target="current_ideation",
            next_question="请说明当前是否有相关想法。",
        ),
    )
    redis = FakeRedis(decode_responses=True)
    memory = RedisSessionMemory(redis)
    pipeline = _orchestrator(tmp_path, RecordingSCAN())
    client = TestClient(create_app(pipeline, redis_memory=memory))
    created = client.post("/v1/session").json()
    sid = created["session_id"]
    expected = [{"role": "system", "text": created["reply"]}]

    def send(text):
        response = client.post("/v1/message", json={"session_id": sid, "text": text})
        assert response.status_code == 200
        reply = response.json()
        expected.extend([
            {"role": "patient", "text": text},
            {"role": "system", "text": reply["reply"]},
        ])
        return reply

    assert send("最近三周我每天都很低落，对以前喜欢的事情没兴趣，晚上睡不好，也没有精力。")["safety"] is None
    first = send("测试风险信号")
    assert first["safety"] == "assessment", first
    assert not first["input_disabled"]
    assert pipeline.memory.store.get_referral(sid) is None
    return pipeline, client, redis, memory, sid, expected, send


@pytest.mark.parametrize("urgent", [True, False])
def test_referral_transcript_survives_redis_expiry_and_backend_restart(
    monkeypatch, tmp_path, urgent,
):
    pipeline, client, redis, memory, sid, expected, send = setup_referral(monkeypatch, tmp_path)
    for answer in ["是", "否", "否", "否"]:
        reply = send(answer)
        assert reply["safety"] == "assessment"
        assert pipeline.memory.store.get_referral(sid) is None
    reply = send("是" if urgent else "否")
    if not urgent:
        assert reply["safety"] == "assessment"
        reply = send("不想回答")
    assert reply["safety"] == ("urgent_referral" if urgent else "professional_referral")
    assert reply["input_disabled"] and reply["referral_saved"]
    snapshot_url = f"/v1/session/{sid}"
    assert client.get(snapshot_url).json()["status"] == reply

    archived = pipeline.memory.store.get_referral(sid)
    assert [{"role": m["role"], "text": m["text"]} for m in archived["messages"]] == expected
    assert all(m["message_id"] and m["ts"] for m in archived["messages"])
    assert archived["safety_passport"]["decision_path"] == ("clinical_crisis" if urgent else "safety_pause")
    summary = pipeline.memory.get_by_session(sid)
    assert summary.termination == "safety_stop" and summary.final_route == "L1_SAFETY_HOLD"
    assert client.post(f"/v1/session/{sid}/resume").status_code == 409
    assert client.post(f"/v1/session/{sid}/end").status_code == 409
    assert client.post(f"/v1/session/{sid}/save-referral").json() == {"saved": True}
    assert pipeline.memory.count() == 1
    assert pipeline.memory.store.get_referral(sid)["messages"] == archived["messages"]

    state_key, messages_key, _ = memory._keys(sid)
    redis.delete(state_key, messages_key)
    pipeline.memory.close()
    restarted = _orchestrator(tmp_path, RecordingSCAN())
    other_client = TestClient(create_app(restarted, redis_memory=memory))
    url = f"/v1/session/{sid}/messages?limit=100"
    assert other_client.get(url).status_code == 404
    assert other_client.get(snapshot_url).status_code == 404
    other_client.cookies.update(client.cookies)
    restored = other_client.get(url)
    assert restored.status_code == 200 and restored.json() == expected
    assert restored.headers["cache-control"] == "no-store"
    assert other_client.get(snapshot_url).json() == {"status": reply, "messages": expected}
    assert restarted.memory.recall(summary.patient_ref).cycles == 1
    assert len(restarted.memory.store.get_referral(sid)["messages"]) == len(expected)


def test_sqlite_failure_keeps_referral_active_and_retry_saves_every_message(monkeypatch, tmp_path):
    pipeline, client, _, _, sid, expected, send = setup_referral(monkeypatch, tmp_path)
    with sqlite3.connect(pipeline.memory.store.db_path) as connection:
        connection.execute("""
            CREATE TRIGGER fail_referral BEFORE INSERT ON safety_referrals
            BEGIN SELECT RAISE(ABORT, 'fixture write failure'); END
        """)
    for answer in ["是", "否", "否", "否", "是"]:
        reply = send(answer)
    assert reply["safety"] == "urgent_referral" and reply["input_disabled"]
    assert not reply["referral_saved"]
    assert pipeline.memory.count() == 0
    assert client.post(f"/v1/session/{sid}/save-referral").status_code == 503

    with sqlite3.connect(pipeline.memory.store.db_path) as connection:
        connection.execute("DROP TRIGGER fail_referral")
    assert client.post(f"/v1/session/{sid}/save-referral").json() == {"saved": True}
    archived = pipeline.memory.store.get_referral(sid)
    assert [{"role": m["role"], "text": m["text"]} for m in archived["messages"]] == expected
    assert pipeline.memory.count() == 1
