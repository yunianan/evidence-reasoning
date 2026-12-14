from __future__ import annotations

import uuid
from collections.abc import Callable, Collection
from datetime import datetime, timedelta, timezone
from typing import Any

from layers.layer2.guards import (
    L2EntranceGuard,
    L2EntranceGuardError,
    merge_persistent_controls,
)
from layers.layer2.llm import L2ModelUnavailable, ask_scan_model
from layers.layer2.profile import build_clinical_intake, is_sufficient
from layers.layer2.profile.scan import build_scan_profile
from layers.layer2.scan_assessment import (
    SCAN_INTERVIEW_FLAG, ScanJudgmentInvalid, advance_scan_assessment, phrase_other_concerns,
)
from layers.layer2.schemas import (
    ClinicalIntake,
    ConfirmationDecision,
    DialogueResult,
    ExpectedDialogueInput,
    L2SessionState,
    L2Turn,
)
from layers.layer2.session import L2SessionStore
from shared.clinical_profile import L3_REJECTED_DIRECTION_PREFIX, rejected_scan_directions
from shared.scan_profile_fields import SCAN_DEFERRED_FIELD_PREFIX


class L2AssessmentService:
    """WHO SCAN 评估服务。"""

    def __init__(
        self,
        *,
        store: L2SessionStore | None = None,
        entrance_guard: L2EntranceGuard | None = None,
        scan_ask: Callable[[str], str] | None = None,
    ) -> None:
        self.store = store or L2SessionStore()
        self.entrance_guard = entrance_guard or L2EntranceGuard()
        self.scan_ask = scan_ask or ask_scan_model

    def create_session(
        self,
        safety_passport: dict[str, Any],
        session_id: str | None = None,
        *,
        prior_memory: dict[str, Any] | None = None,
    ) -> str:
        sid = session_id or str(safety_passport.get("session_id") or uuid.uuid4().hex)
        self.entrance_guard.verify(safety_passport, session_id=sid)
        controls = merge_persistent_controls([], safety_passport)
        state = L2SessionState(
            session_id=sid,
            interview_date=datetime.now(timezone(timedelta(hours=8))).date().isoformat(),
            safety_passport=dict(safety_passport),
            active_safety_controls=controls,
            prior_memory=dict(prior_memory) if prior_memory else None,
            flags=[SCAN_INTERVIEW_FLAG],
        )
        self.store.create(state)
        return sid

    def update_safety_passport(
        self, session_id: str, safety_passport: dict[str, Any]
    ) -> None:
        self.entrance_guard.verify(safety_passport, session_id=session_id)
        state = self.store.snapshot(session_id)
        if state.interview_date is None:
            state.interview_date = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        state.active_safety_controls = merge_persistent_controls(
            state.active_safety_controls, safety_passport
        )
        state.safety_passport = dict(safety_passport)
        self.store.replace(state)

    def handle_message(
        self,
        session_id: str,
        patient_text: str,
        *,
        expected_input: ExpectedDialogueInput = "auto",
        message_id: str | None = None,
    ) -> DialogueResult:
        if not patient_text.strip():
            return DialogueResult(
                accepted=False,
                reply="请告诉我你现在想表达的内容。",
                awaiting=expected_input,
                error_code="L2_EMPTY_INPUT",
            )

        original = self.store.get(session_id)
        if original.confirmation_status == "paused":
            return DialogueResult(
                accepted=False,
                reply="当前评估已经按你的选择暂停。",
                awaiting="free_text",
                error_code="L2_SESSION_PAUSED",
            )
        if not message_id or not self._has_fresh_message(original, message_id):
            return DialogueResult(
                accepted=False,
                reply="安全接口暂时不可用，当前消息无法继续处理。",
                awaiting=expected_input,
                error_code="L2_SAFETY_MESSAGE_BINDING_INVALID",
            )

        state = self.store.snapshot(session_id)
        return self._handle_scan_message(state, patient_text, message_id=message_id)

    def _handle_scan_message(
        self, state: L2SessionState, patient_text: str, *, message_id: str,
    ) -> DialogueResult:
        patient_message = {"role": "patient", "message_id": message_id, "text": patient_text}
        try:
            turn = advance_scan_assessment(
                [*state.messages, patient_message],
                session_id=state.session_id,
                safety_passport=state.safety_passport,
                active_safety_controls=state.active_safety_controls,
                ask=self.scan_ask,
                entrance_guard=self.entrance_guard,
                rejected_directions=rejected_scan_directions(state.flags),
            )
        except L2EntranceGuardError:
            return DialogueResult(
                accepted=False,
                reply="安全接口暂时不可用，当前消息无法继续处理。",
                awaiting="free_text",
                error_code="L2_SAFETY_MESSAGE_BINDING_INVALID",
            )
        except L2ModelUnavailable:
            return self._model_error()
        except ScanJudgmentInvalid:
            return self._model_output_error()

        action = turn["action"]
        paused = action == "pause"
        stage_before = state.current_stage
        state.turn_index += 1
        if not paused:
            state.current_stage = "focusing"
        state.active_safety_controls = turn["active_safety_controls"]
        if paused:
            state.confirmation_status = "paused"
        state.consumed_l1_message_ids.append(message_id)
        state.messages.extend([patient_message, turn["assistant_message"]])
        state.flags = [
            flag for flag in state.flags if not flag.startswith(SCAN_DEFERRED_FIELD_PREFIX)
        ] + [
            f"{SCAN_DEFERRED_FIELD_PREFIX}{key}" for key, status in turn["field_outcomes"].items()
            if status == "deferred"
        ]
        state.scan_profile = build_scan_profile(state, turn)
        self.store.replace(state)
        return DialogueResult(
            accepted=True,
            reply=turn["reply"],
            awaiting="free_text",
            l2_turn=L2Turn(
                stage_before=stage_before,
                stage_after=state.current_stage,
                input_type="pause" if paused else "free_narrative",
                transition_reason=f"scan_{action}",
                response_goal="了解患者此刻愿意分享的情况",
            ),
            confirmation_decision="pause" if paused else None,
        )

    def resume_scan_interview(self, session_id: str) -> None:
        state = self.store.snapshot(session_id)
        if state.confirmation_status != "paused":
            raise ValueError("当前 SCAN 访谈没有暂停")
        state.confirmation_status = "not_requested"
        self.store.replace(state)

    def continue_with_other_directions(self, session_id: str, rejected: Collection[str]) -> str | None:
        state = self.store.snapshot(session_id)
        newly_rejected = set(rejected) - rejected_scan_directions(state.flags)
        if not newly_rejected:
            return None
        for direction in sorted(newly_rejected):
            state.flags.append(f"{L3_REJECTED_DIRECTION_PREFIX}{direction}")
        reply = phrase_other_concerns(
            state.messages,
            avoid_trauma="avoid_trauma_probing" in state.active_safety_controls,
            ask=self.scan_ask,
        )
        state.confirmation_status = "not_requested"
        state.messages.append({
            "role": "assistant", "message_id": uuid.uuid4().hex, "text": reply, "scan_node": "",
        })
        self.store.replace(state)
        return reply

    @staticmethod
    def _has_fresh_message(state: L2SessionState, message_id: str) -> bool:
        return (
            message_id == state.safety_passport.get("message_id")
            and message_id not in state.consumed_l1_message_ids
        )

    def prepare_follow_up_answer(self, session_id: str, text: str, *, message_id: str) -> L2SessionState | None:
        """核验 Layer 3 追问的回复，交给调用方与证据一同保存。"""
        state = self.store.snapshot(session_id)
        self.entrance_guard.verify(state.safety_passport, session_id=session_id)
        if not text.strip() or not self._has_fresh_message(state, message_id):
            return None
        state.turn_index += 1
        state.consumed_l1_message_ids.append(message_id)
        state.messages.append({"role": "patient", "message_id": message_id, "text": text})
        return state

    def confirm_profile(
        self, session_id: str, decision: ConfirmationDecision
    ) -> ClinicalIntake:
        state = self.store.snapshot(session_id)
        self._apply_confirmation(state, decision)
        state.missing_dimensions = build_clinical_intake(state).missing_dimensions
        self.store.replace(state)
        return build_clinical_intake(state)

    def build_clinical_intake(self, session_id: str) -> ClinicalIntake:
        return build_clinical_intake(self.store.snapshot(session_id))

    def get_session_snapshot(self, session_id: str) -> L2SessionState:
        return self.store.snapshot(session_id)

    @staticmethod
    def _apply_confirmation(
        state: L2SessionState, decision: ConfirmationDecision
    ) -> None:
        if decision == "continue":
            if not is_sufficient(state):
                return
            state.confirmation_status = "confirmed"
        elif decision == "revise":
            state.confirmation_status = "revision_requested"
            state.current_stage = "focusing"
        else:
            state.confirmation_status = "paused"

    @staticmethod
    def _model_error() -> DialogueResult:
        return DialogueResult(
            accepted=False,
            reply="对话评估模型暂时不可用，当前消息未被记录，本次会话已结束。",
            error_code="L2_MODEL_UNAVAILABLE",
        )

    @staticmethod
    def _model_output_error() -> DialogueResult:
        return DialogueResult(
            accepted=False,
            reply="这条消息暂未通过访谈校验。之前的访谈进度已保留，请重试这条消息。",
            error_code="L2_MODEL_OUTPUT_INVALID",
        )
