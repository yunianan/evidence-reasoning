import json

from fakeredis import FakeRedis
from fastapi.testclient import TestClient

from layers.layer1.asq import ASQ_QUESTIONS
from layers.layer1.detector import snapshot_session
from orchestration.redis_memory import RedisSessionMemory
from tests.scan_test_double import controlled_scan
from tests.test_icd10_orchestrator import PENDING, review_for, start_session
from tests.test_top_level_orchestrator import _orchestrator, _safe_passport
from web_api import create_app


def test_asq_and_recent_messages_survive_new_backend(monkeypatch, tmp_path):
    monkeypatch.setattr("layers.layer1.detector.llm_classify", lambda *_: {"llm_score": 2})
    redis = FakeRedis(decode_responses=True)
    memory = RedisSessionMemory(redis)
    pipeline = _orchestrator(tmp_path)
    first_client = TestClient(create_app(pipeline, redis_memory=memory))

    started = first_client.post("/v1/session")
    assert started.status_code == 201
    sid = started.json()["session_id"]
    first = first_client.post("/v1/message", json={"session_id": sid, "text": "测试触发安全筛查"})
    assert first.status_code == 200
    assert ASQ_QUESTIONS[1] in first.json()["reply"]
    assert snapshot_session(sid) is None

    restarted = TestClient(create_app(_orchestrator(tmp_path), redis_memory=memory))
    resumed = restarted.post("/v1/message", json={"session_id": sid, "text": "否"})
    assert resumed.status_code == 200
    assert ASQ_QUESTIONS[2] in resumed.json()["reply"]
    assert resumed.json()["safety"] == "assessment"
    state_key, messages_key, _ = memory._keys(sid)
    state = json.loads(redis.hget(state_key, "l1"))
    assert state["asq"]["answers"] == {"1": False}
    assert redis.type(state_key) == "hash" and redis.type(messages_key) == "list"

    url = f"/v1/session/{sid}/messages?limit=2"
    snapshot_url = f"/v1/session/{sid}"
    assert restarted.get(url).status_code == 404
    assert restarted.get(snapshot_url).status_code == 404
    other_client = TestClient(create_app(_orchestrator(tmp_path), redis_memory=memory))
    assert other_client.post("/v1/session").status_code == 201
    assert other_client.get(snapshot_url).status_code == 404
    restarted.cookies.update(first_client.cookies)
    history = restarted.get(url)
    assert history.headers["cache-control"] == "no-store"
    assert history.json() == [
        {"role": "patient", "text": "否"},
        {"role": "system", "text": resumed.json()["reply"]},
    ]
    restored = restarted.get(snapshot_url)
    assert restored.status_code == 200
    assert restored.headers["cache-control"] == "no-store"
    assert restored.json()["status"] == resumed.json()
    assert restored.json()["messages"][-2:] == history.json()


def test_state_and_transcript_renew_and_expire_together(monkeypatch, tmp_path):
    monkeypatch.setattr("layers.layer1.detector.llm_classify", lambda *_: {"llm_score": 2})
    redis = FakeRedis(decode_responses=True)
    memory = RedisSessionMemory(redis)
    client = TestClient(create_app(_orchestrator(tmp_path), redis_memory=memory))
    sid = client.post("/v1/session").json()["session_id"]
    state_key, messages_key, lock_key = memory._keys(sid)
    assert redis.ttl(state_key) == redis.ttl(messages_key) == 1800

    redis.expire(state_key, 10)
    redis.expire(messages_key, 10)
    message = {"session_id": sid, "text": "测试续期"}
    redis.set(lock_key, "another-worker", ex=10)
    assert client.post("/v1/message", json=message).status_code == 409
    assert redis.llen(messages_key) == 1
    redis.delete(lock_key)
    assert client.post("/v1/message", json=message).status_code == 200
    assert redis.ttl(state_key) == redis.ttl(messages_key) == 1800
    assert not redis.exists(lock_key)

    redis.expireat(state_key, 1)
    redis.expireat(messages_key, 1)
    assert client.post("/v1/message", json=message).status_code == 404
    assert client.get(f"/v1/session/{sid}/messages").status_code == 404
    assert client.get(f"/v1/session/{sid}").status_code == 404
    assert not redis.exists(state_key, messages_key, lock_key)


def test_web_scan_pause_can_be_restored_and_resumed(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    pipeline = _orchestrator(tmp_path)
    pause_text = "我想暂停访谈。"

    def scan(prompt: str) -> str:
        if not prompt.startswith("【SCAN 提问】") and json.loads(prompt.splitlines()[-1])["transcript"][-1]["text"] == pause_text:
            return json.dumps({
                "answer": {"status": "pause", "quote": pause_text, "missing": ""},
                "directions": [], "findings": [],
            })
        return controlled_scan(prompt)

    pipeline.l2.scan_ask = scan
    memory = RedisSessionMemory(FakeRedis(decode_responses=True))
    client = TestClient(create_app(pipeline, redis_memory=memory))
    sid = client.post("/v1/session").json()["session_id"]
    paused = client.post("/v1/message", json={"session_id": sid, "text": pause_text})
    assert paused.status_code == 200 and paused.json()["stage"] == "paused"

    browser = TestClient(create_app(_orchestrator(tmp_path), redis_memory=memory))
    browser.cookies.update(client.cookies)
    restored = browser.get(f"/v1/session/{sid}").json()["status"]
    assert restored == paused.json()
    assert restored["input_disabled"] and restored["scale"] is None
    resumed = browser.post(f"/v1/session/{sid}/resume")
    assert resumed.status_code == 200 and resumed.json()["stage"] == "interview"
    assert not resumed.json()["input_disabled"] and resumed.json()["scale"] is None


def test_pending_icd10_and_treatment_restore_between_turns(monkeypatch, tmp_path):
    original, old_sid, _ = start_session(monkeypatch, tmp_path)
    first = original.confirm_patient_profile(old_sid, "continue")
    assert first.reply == PENDING["social.fear"][0]

    redis = FakeRedis(decode_responses=True)
    memory = RedisSessionMemory(redis)
    memory.start(original, old_sid, first.reply)
    original.release_session(old_sid)
    pipeline = _orchestrator(tmp_path)
    with memory.turn(pipeline, old_sid) as save:
        answer = PENDING["social.fear"][1]
        second = pipeline.handle_message(old_sid, answer)
        assert second.reply == PENDING["social.distress"][0]
        save((("patient", answer), ("system", second.reply)))
    with memory.turn(pipeline, old_sid) as save:
        answer = PENDING["social.distress"][1]
        assert pipeline.handle_message(old_sid, answer).route == "MANUAL_REVIEW"
        tree_id = pipeline.get_session_snapshot(old_sid).l3_raw["model_result"]["session_id"]
        outcome = pipeline.submit_icd10_review(old_sid, review_for(tree_id))
        assert outcome.route == "L4"
        save((("patient", answer), ("system", outcome.reply)))
    restarted = _orchestrator(tmp_path)
    with memory.turn(restarted, old_sid) as save:
        text = "我想先谈谈工作中遇到的困难。"
        outcome = restarted.handle_message(old_sid, text)
        assert outcome.route == "L4"
        assert restarted.l4.store.get(old_sid).history[0].content == text
        save((("patient", text), ("system", outcome.reply)))
    with memory.turn(_orchestrator(tmp_path), old_sid):
        state = json.loads(redis.hget(memory._keys(old_sid)[0], "l4"))
        assert len(state["history"]) == 2
