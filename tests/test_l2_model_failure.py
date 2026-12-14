import logging

import pytest
from fakeredis import FakeRedis
from fastapi.testclient import TestClient

from layers.layer2.llm import client
from orchestration.redis_memory import RedisSessionMemory
from tests.scan_test_double import controlled_scan
from tests.test_top_level_orchestrator import _orchestrator, _safe_passport
from web_api import create_app


@pytest.mark.parametrize(("base_url", "settings"), [
    ("https://api.deepseek.com", {"timeout": 60.0, "response_format": {"type": "json_object"}}),
    ("https://dashscope.aliyuncs.com/compatible-mode/v1", {
        "timeout": 60.0, "response_format": {"type": "json_object"}, "extra_body": {"enable_thinking": False},
    }),
])
def test_scan_uses_l2_request_options(monkeypatch, base_url, settings):
    monkeypatch.delenv("L2_LLM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    calls = []
    monkeypatch.setattr(client, "ask_llm", lambda prompt, **kwargs: calls.append((prompt, kwargs)) or "{}")
    assert client.ask_scan_model("test") == "{}"
    assert calls == [("test", settings)]


def test_scan_timeout_can_be_configured(monkeypatch):
    monkeypatch.setenv("L2_LLM_TIMEOUT_SECONDS", "90")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    seen = []
    monkeypatch.setattr(client, "ask_llm", lambda prompt, **kwargs: seen.append(kwargs) or "{}")
    client.ask_scan_model("test")
    assert seen == [{"timeout": 90.0, "response_format": {"type": "json_object"}}]


@pytest.mark.parametrize("value", ["invalid", "0", "301"])
def test_invalid_scan_timeout_does_not_request_api(monkeypatch, caplog, value):
    monkeypatch.setenv("L2_LLM_TIMEOUT_SECONDS", value)
    monkeypatch.setattr(client, "ask_llm", lambda *args, **kwargs: pytest.fail("timeout validation must run first"))
    with caplog.at_level(logging.ERROR), pytest.raises(client.L2ModelUnavailable):
        client.ask_scan_model("test")
    assert "L2.scan.api_request" in caplog.text and "ValueError" in caplog.text


def test_scan_api_does_not_log_private_error_content(monkeypatch, caplog):
    def unavailable(*args, **kwargs):
        raise TimeoutError("secret-key patient-private-text")

    monkeypatch.setattr(client, "ask_llm", unavailable)
    with caplog.at_level(logging.ERROR), pytest.raises(client.L2ModelUnavailable):
        client.ask_scan_model("test")
    assert "TimeoutError" in caplog.text
    assert "secret-key" not in caplog.text and "patient-private-text" not in caplog.text


def test_scan_model_unavailable_stops_session_without_committing(monkeypatch, tmp_path):
    def respond(_prompt):
        raise client.L2ModelUnavailable("test")

    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    pipeline = _orchestrator(tmp_path)
    pipeline.l2.scan_ask = respond
    sid = pipeline.create_session().session_id
    result = pipeline.handle_message(sid, "最近有些压力。")
    assert result.route == "STOPPED" and result.terminal
    assert "模型暂时不可用" in result.reply
    saved = pipeline.l2.get_session_snapshot(sid)
    assert saved.messages == [] and saved.consumed_l1_message_ids == [] and saved.turn_index == 0


def test_scan_recovers_from_one_invalid_model_reply(monkeypatch, tmp_path):
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    pipeline = _orchestrator(tmp_path)
    calls = []

    def respond(prompt):
        calls.append(prompt)
        return '{"answer": {}}' if len(calls) == 1 else controlled_scan(prompt)

    pipeline.l2.scan_ask = respond
    sid = pipeline.create_session().session_id
    outcome = pipeline.handle_message(sid, "最近有些工作压力。")
    assert outcome.route == "L2_INTERVIEW" and outcome.waiting_for == "free_text"
    assert len([prompt for prompt in calls if prompt.startswith("【SCAN 回答判断】")]) == 2
    assert pipeline.l2.get_session_snapshot(sid).turn_index == 1


@pytest.mark.parametrize("use_redis", [False, True])
def test_web_scan_retry_preserves_session_and_accepted_messages(monkeypatch, tmp_path, use_redis):
    monkeypatch.setattr("orchestration.orchestrator.safety_detect", _safe_passport)
    pipeline = _orchestrator(tmp_path)
    memory = RedisSessionMemory(FakeRedis(decode_responses=True)) if use_redis else None
    browser = TestClient(create_app(pipeline, redis_memory=memory))
    sid = browser.post("/v1/session").json()["session_id"]
    snapshot_url = f"/v1/session/{sid}"

    def send(text):
        reply = browser.post("/v1/message", json={"session_id": sid, "text": text})
        assert reply.status_code == 200
        return reply.json()

    first = "这段时间工作压力比较大。"
    second = "昨天临下班时才收到一件着急的任务。"
    assert send(first)["stage"] == "interview"
    pipeline.l2.scan_ask = lambda _: "{}"
    rejected = send(second)
    assert rejected["message_accepted"] is False
    assert rejected["stage"] == "interview" and rejected["input_disabled"] is False
    snapshot = browser.get(snapshot_url).json()
    assert [m["text"] for m in snapshot["messages"] if m["role"] == "patient"] == [first]

    pipeline.l2.scan_ask = controlled_scan
    accepted = send(second)
    assert accepted["stage"] == "interview" and accepted.get("message_accepted", True)
    snapshot = browser.get(snapshot_url).json()
    assert [m["text"] for m in snapshot["messages"] if m["role"] == "patient"] == [first, second]
    if memory:
        messages = browser.get(f"{snapshot_url}/messages").json()
        assert [m["text"] for m in messages if m["role"] == "patient"] == [first, second]
