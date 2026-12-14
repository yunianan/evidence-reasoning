import json
from pathlib import Path

from fastapi.testclient import TestClient

from layers.layer4.api.server import create_app
from layers.layer4.config import Settings
from layers.layer4.llm.mock import MockBackend
from layers.layer4.review.mock_reviewer import MockReviewer
from layers.layer4.planning.turn_planner import TurnInstructionPlanner
from layers.layer4.service import L4Service
from tests.instruction_test_double import ControlledTreatmentModel

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"

def _client():
    service = L4Service(
        Settings(_env_file=None, llm_provider="mock", review_mode="mock"),
        turn_planner=TurnInstructionPlanner(ControlledTreatmentModel()),
    )
    return TestClient(create_app(service=service))


def _session_payload(session_id=None):
    report = json.loads((EXAMPLES / "sample_diagnostic_report.json").read_text(encoding="utf-8"))
    payload = {"report": report}
    if session_id:
        payload["session_id"] = session_id
    return payload


def test_healthz():
    resp = _client().get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_create_session_and_turn_flow():
    client = _client()
    resp = client.post("/v1/l4/session", json=_session_payload("s-api"))
    assert resp.status_code == 200
    assert resp.json()["session_id"] == "s-api"

    payload = {"session_id": "s-api", "user_message": "我最近压力很大，睡不好。"}
    assert client.post("/v1/l4/turn", json={**payload, "turn": {}}).status_code == 422
    resp = client.post("/v1/l4/turn", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["l4_substage"] == "L4-L1"
    assert body["reply"]
    assert body["l5_context"]["l4_substage"] == "L4-L1"
    assert body["summary"]["layer_id"] == "L4"


def test_turn_unknown_session_404():
    resp = _client().post("/v1/l4/turn", json={
        "session_id": "nope",
        "user_message": "hi",
    })
    assert resp.status_code == 404


def test_rewrite_endpoint():
    client = _client()
    client.post("/v1/l4/session", json=_session_payload("s-rw"))
    message = {"session_id": "s-rw", "user_message": "hi"}
    turn = client.post("/v1/l4/turn", json=message).json()["l5_context"]["instructions"]["L3"]
    assert client.post("/v1/l4/rewrite", json={
        **message, "turn": {**turn, "turn_number": 2},
        "fix_instruction": "保留患者原话",
    }).status_code == 422
    resp = client.post("/v1/l4/rewrite", json={
        **message, "turn": turn,
        "fix_instruction": "删除确定性措辞，改为初步印象",
    })
    assert resp.status_code == 200
    assert resp.json()["reply"]


def test_rewrite_does_not_persist_history_or_advance_state():
    backend = MockBackend(default='{"reply": "好的，我们继续。", "stage_complete": true, "reason": ""}')
    service = L4Service(
        Settings(_env_file=None), backend=backend, reviewer=MockReviewer(),
        turn_planner=TurnInstructionPlanner(ControlledTreatmentModel()),
    )
    client = TestClient(create_app(service=service))
    client.post("/v1/l4/session", json=_session_payload("s-rw2"))

    resp = client.post("/v1/l4/turn", json={
        "session_id": "s-rw2",
        "user_message": "我最近压力很大，晚上总是睡不好。",
    })
    assert resp.status_code == 200

    resp = client.post("/v1/l4/rewrite", json={
        "session_id": "s-rw2",
        "user_message": "我最近压力很大，晚上总是睡不好。",
        "turn": resp.json()["l5_context"]["instructions"]["L3"],
        "fix_instruction": "删除确定性措辞，改为初步印象",
    })
    assert resp.status_code == 200
    assert resp.json()["reply"]

    sd = service.store.get("s-rw2")
    assert len(sd.history) == 2
    assert len(sd.l3_history) == 1
    assert sd.machine.current == "L4-L1"
