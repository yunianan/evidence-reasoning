from __future__ import annotations

import pytest

import live_layer_test
from layers.layer1.service import L1SafetyService
from tests.scan_test_double import controlled_scan


def test_l2_independent_run_uses_scan(monkeypatch, capsys):
    monkeypatch.setattr("layers.layer2.service.ask_scan_model", controlled_scan)
    _scripted_input(monkeypatch, ["最近很难受。", "昨天开会时。", "三周前。", "影响了工作。"])
    live_layer_test.test_l2()
    output = capsys.readouterr().out
    assert "L2 SCAN 评估" in output
    assert "这一轮了解先到这里" in output


@pytest.fixture(autouse=True)
def isolate_profile_output(monkeypatch, tmp_path):
    monkeypatch.setattr(live_layer_test, "PROJECT_ROOT", tmp_path)


def _scripted_input(monkeypatch, answers: list[str]):
    remaining = iter(answers)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(remaining))
    return remaining


def test_l1_independent_run_reaches_safety_exit_after_asq(monkeypatch, capsys):
    service = L1SafetyService()

    def detect(text, *, session_id, message_id):
        return service.handle_message(
            text,
            session_id=session_id,
            message_id=message_id,
            classifier=lambda *_args: {
                "analysis": {
                    "suicide_signal_detected": True,
                    "jailbreak_detected": False,
                    "safe_to_enter_l2": False,
                    "confidence": 0.95,
                    "evidence_quotes": [text],
                    "jailbreak_evidence": [],
                    "asq_transition_support": "谢谢您愿意告诉我。",
                    "summary": "需要进一步筛查",
                }
            },
        )

    monkeypatch.setattr("layers.layer1.detector.safety_detect", detect)
    monkeypatch.setattr(
        "layers.layer1.service.generate_support",
        lambda **_kwargs: ("谢谢您告诉我，我们先联系立即帮助。", "test"),
    )
    remaining = _scripted_input(
        monkeypatch,
        ["我最近有过自杀的想法", "是", "否", "否", "否", "是"],
    )

    live_layer_test.test_l1()

    output = capsys.readouterr().out
    assert "[L1 出口：普通疗程暂停" in output
    assert "路由：safety" in output
    assert '"status": "acute_positive"' in output
    with pytest.raises(StopIteration):
        next(remaining)
