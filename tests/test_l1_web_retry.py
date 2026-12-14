import json

import httpx
from fakeredis import FakeRedis
from fastapi.testclient import TestClient
from openai import APIConnectionError
import pytest

from layers.layer1 import risk_classifier
from orchestration.redis_memory import RedisSessionMemory
from tests.test_layer1_risk_classifier import VALID
from tests.test_top_level_orchestrator import _orchestrator
from web_api import create_app


@pytest.mark.parametrize("use_redis", [False, True])
def test_l1_connection_failure_keeps_interview_open_and_rechecks_on_retry(monkeypatch, tmp_path, use_redis):
    monkeypatch.delenv("REDIS_URL", raising=False)
    memory = RedisSessionMemory(FakeRedis(decode_responses=True)) if use_redis else None
    pipeline = _orchestrator(tmp_path)
    browser = TestClient(create_app(pipeline, redis_memory=memory))
    sid = browser.post("/v1/session").json()["session_id"]
    text = "最近做什么都提不起劲。"
    calls = []

    def classify(prompt, **_kwargs):
        calls.append(prompt)
        if len(calls) <= 2:
            raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
        return json.dumps(VALID)

    monkeypatch.setattr(risk_classifier, "ask_llm_stream", classify)

    def send():
        response = browser.post("/v1/message", json={"session_id": sid, "text": text})
        assert response.status_code == 200
        return response.json()

    rejected = send()
    assert rejected["stage"] == "interview" and rejected["input_disabled"] is False
    assert rejected["message_accepted"] is False
    status_url = f"/v1/session/{sid}"
    assert all(m["role"] != "patient" for m in browser.get(status_url).json()["messages"])

    accepted = send()
    assert accepted["stage"] == "interview" and accepted.get("message_accepted", True)
    assert len(calls) == 3 and all(text in prompt for prompt in calls)
    messages = browser.get(status_url).json()["messages"]
    assert [m["text"] for m in messages if m["role"] == "patient"] == [text]


def test_l1_invalid_model_output_still_stops_the_interview(monkeypatch, tmp_path):
    monkeypatch.setattr(risk_classifier, "ask_llm_stream", lambda *args, **kwargs: "{}")
    pipeline = _orchestrator(tmp_path)
    sid = pipeline.create_session().session_id

    outcome = pipeline.handle_message(sid, "最近做什么都提不起劲。")

    assert outcome.route == "STOPPED" and outcome.terminal
    assert pipeline.get_session_snapshot(sid).l2_session_id is None
