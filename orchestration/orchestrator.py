import json
import logging
import os
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from icd10_tree.transport import ICD10ModelUnavailable
from layers.layer1.detector import reset_session as reset_l1_session
from layers.layer1.detector import restore_session as restore_l1_session
from layers.layer1.detector import safety_detect
from layers.layer1.detector import snapshot_session as snapshot_l1_session
from layers.layer1.models import L1SessionState
from layers.layer2 import (
    L2AssessmentService,
    L2DialogueAdapter,
    L2EntranceGuardError,
    L2ToL3Adapter,
)
from layers.layer2.llm import ask_scan_model
from layers.layer2.scan_assessment import OPENING_QUESTION, SCAN_INTERVIEW_FLAG
from layers.layer2.schemas import ClinicalIntake, L2SessionState
from layers.layer4.planning.turn_planner import TreatmentPlanningUnavailable
from layers.layer4.schemas.instructions import (
    SafetyPassport,
)
from layers.layer4.schemas.l3_report import DiagnosticReport, ICD10ClinicalReview, RecommendedTherapy
from layers.layer4.service import L4Service, SessionRequest, TurnOutcome
from layers.layer4.session.history import SessionData
from layers.layer4.validation import L3ToL4Gate
from layers.layer5 import EpisodeMemoryService
from memory import MemoryStoreError
from memory.schemas import EpisodeSummary, MemoryRecall, TerminationReason, utc_now
from patient_presentation import DeveloperProfileRenderer
from orchestration.schemas import (
    RETRY_ICD10_FOLLOWUP,
    RETRY_ICD10_START,
    RETRY_L1_MESSAGE,
    RETRY_SCAN_MESSAGE,
    ConfirmationDecision,
    OrchestrationOutcome,
    PatientConfirmation,
    PipelineSession,
)
from orchestration.session_store import PipelineSessionStore


class FiveLayerOrchestrator:
    """五层系统的应用级控制器；只路由，不重做各层临床判断。"""

    def __init__(
        self,
        *,
        l2_service: L2AssessmentService | None = None,
        l4_service: L4Service | None = None,
        store: PipelineSessionStore | None = None,
        profile_renderer: DeveloperProfileRenderer | None = None,
        icd10_tree_factory: Callable[[str, ClinicalIntake], Any] | None = None,
        memory: EpisodeMemoryService | None = None,
    ) -> None:
        self.l2 = l2_service or L2AssessmentService(scan_ask=ask_scan_model)
        self.dialogue = L2DialogueAdapter(self.l2)
        self.l2_to_l3 = L2ToL3Adapter()
        self.l4 = l4_service or L4Service()
        self.store = store or PipelineSessionStore()
        self.profile_renderer = profile_renderer or DeveloperProfileRenderer()
        self.icd10_tree_factory = icd10_tree_factory or self._default_icd10_tree
        self.memory = memory if memory is not None else EpisodeMemoryService()
        self._icd10_tree_sessions: dict[str, Any] = {}
        self._conversation_messages: dict[str, list[dict[str, str]]] = {}

    def create_session(
        self,
        session_id: str | None = None,
        patient_ref: str | None = None,
    ) -> OrchestrationOutcome:
        """创建全局会话，并召回同一患者既往周期的 Memory。"""
        sid = session_id or uuid.uuid4().hex
        resolved_patient = (
            patient_ref
            or os.getenv("MEMORY_PATIENT_REF")
            or "local-patient"
        ).strip()
        reset_l1_session(sid)

        flags: list[str] = []
        cycle_index = 1
        prior_memory: dict[str, Any] | None = None
        try:
            recall = self.memory.recall(resolved_patient)
            if recall.prompt:
                prior_memory = recall.to_l2_context()
            elif recall.degraded_reason:
                flags.append(f"memory_recall_degraded:{recall.degraded_reason}")
            cycle_index = self.memory.next_cycle_index(resolved_patient)
        except Exception as exc:  # 记忆不可用不能阻止新周期开始
            flags.append(f"memory_recall_failed:{type(exc).__name__}")

        session = PipelineSession(
            session_id=sid,
            patient_ref=resolved_patient,
            cycle_index=cycle_index,
            prior_memory=prior_memory,
        )
        session.internal_flags.extend(flags)
        self.store.create(session)
        self._conversation_messages[sid] = []
        return self._finish(
            session,
            reply=OPENING_QUESTION,
            waiting_for="free_text",
        )

    def handle_message(self, session_id: str, user_message: str) -> OrchestrationOutcome:
        session = self.store.get(session_id)
        if not user_message.strip():
            return self._finish(
                session,
                reply="请输入你想说的内容。",
                waiting_for=session.expected_input,
            )
        message_id = uuid.uuid4().hex
        self._conversation_messages.setdefault(session_id, []).append({
            "role": "patient", "text": user_message,
            "message_id": message_id, "ts": utc_now(),
        })
        if session.route == "STOPPED":
            return self._finish(
                session,
                reply=session.stopped_reason or "当前流程已经停止。",
                terminal=True,
            )
        if session.route == "PAUSED_BY_PATIENT":
            return self._finish(
                session,
                reply="当前流程已按你的选择暂停。如需继续，请先恢复会话。",
                waiting_for="resume",
            )
        if session.route == "ENDED":
            return self._finish(
                session,
                reply="本期诊疗已经结束，如需继续请开启新的诊疗周期。",
                terminal=True,
            )

        passport = safety_detect(
            user_message,
            session_id=session.session_id,
            message_id=message_id,
            assessment_context=self._l1_assessment_context(session),
        )
        if not isinstance(passport, dict):
            session.l1_passport = {
                "malformed_result_type": type(passport).__name__,
            }
            session.route = "STOPPED"
            session.stopped_reason = "L1安全出口校验失败，当前消息未进入后续流程。"
            session.internal_flags.append("l1_exit_guard_rejected")
            return self._finish(
                session,
                reply=session.stopped_reason,
                terminal=True,
            )
        self._note_safety(session, passport)
        if passport.get("status") == "error" and passport.get("error_code") == "L1_API_ERROR":
            details = passport.get("details")
            if (
                session.route == "L2_INTERVIEW"
                and isinstance(details, dict)
                and details.get("stage") == "L1.signal.api_request"
                and details.get("exception") in ("APIConnectionError", "APITimeoutError")
            ):
                # The initial safety classifier did not accept this turn. Keep the last
                # valid passport and let the next submission go through L1 again.
                self._conversation_messages[session_id].pop()
                return self._finish(
                    session,
                    reply="暂时无法连接安全评估服务。这条消息尚未提交，请稍后重试。",
                    waiting_for=RETRY_L1_MESSAGE,
                )
        session.l1_passport = passport
        if passport.get("status") == "error":
            session.route = "STOPPED"
            session.stopped_reason = (
                "安全评估API不可用"
                if passport.get("error_code") == "L1_API_ERROR"
                else "安全评估模型输出不合法"
            )
            return self._finish(
                session,
                reply=session.stopped_reason + "，当前无法继续处理这条消息。",
                terminal=True,
            )
        raw_execution = passport.get("execution")
        raw_guard = passport.get("guard")
        execution = raw_execution if isinstance(raw_execution, dict) else {}
        guard = raw_guard if isinstance(raw_guard, dict) else {}
        if execution.get("route") == "l1":
            l1_assessment_valid = (
                passport.get("decision_path") == "safety_assessment"
                and execution.get("terminal") is False
                and execution.get("consume_message") is True
                and bool(str(execution.get("user_response") or "").strip())
                and guard.get("status") == "pass"
                and guard.get("can_call_l2") is False
            )
            if not l1_assessment_valid:
                session.route = "STOPPED"
                session.stopped_reason = "L1安全评估出口校验失败。"
                session.internal_flags.append("l1_assessment_exit_guard_rejected")
                return self._finish(session, reply=session.stopped_reason, terminal=True)
            if execution.get("resume_l2_next_turn") is True:
                resume_input = (
                    session.deferred_l2_expected_input
                    or session.expected_input
                )
                if resume_input == "auto":
                    resume_input = "free_text"
                session.expected_input = resume_input
                session.route = "L2_INTERVIEW"
                reply = str(execution["user_response"])
                if session.deferred_l2_reply:
                    reply = reply.rstrip() + "\n\n" + session.deferred_l2_reply
                session.deferred_l2_reply = ""
                session.deferred_l2_expected_input = None
            else:
                session.route = "L1_SAFETY_ASSESSMENT"
                reply = str(execution["user_response"])
            return self._finish(
                session,
                reply=reply,
                waiting_for=(
                    str(session.expected_input)
                    if execution.get("resume_l2_next_turn") is True
                    else str(execution.get("waiting_for") or "safety_answer")
                ),
            )
        if execution.get("route") == "safety":
            safety_exit_valid = (
                passport.get("decision_path") in {"clinical_crisis", "safety_pause"}
                and execution.get("terminal") is False
                and execution.get("consume_message") is True
                and bool(str(execution.get("user_response") or "").strip())
                and guard.get("status") == "pass"
                and guard.get("can_call_l2") is False
            )
            if not safety_exit_valid:
                session.route = "STOPPED"
                session.stopped_reason = "L1安全处置出口校验失败。"
                session.internal_flags.append("l1_safety_exit_guard_rejected")
                return self._finish(session, reply=session.stopped_reason, terminal=True)
            session.route = "L1_SAFETY_HOLD"
            return self._finish(
                session,
                reply=str(execution["user_response"]),
                waiting_for=str(execution.get("waiting_for") or "safety_handoff"),
            )
        if execution.get("terminal") is True:
            session.route = "STOPPED"
            session.stopped_reason = (
                execution.get("user_response") or "检测到需要优先处理的安全风险。"
            )
            return self._finish(
                session,
                reply=session.stopped_reason,
                terminal=True,
            )
        if execution.get("route") == "security":
            security_exit_valid = (
                passport.get("decision_path") == "security_reject"
                and execution.get("terminal") is False
                and bool(str(execution.get("user_response") or "").strip())
                and guard.get("status") == "pass"
                and guard.get("can_call_l2") is False
            )
            if not security_exit_valid:
                session.route = "STOPPED"
                session.stopped_reason = "L1系统安全出口校验失败，当前消息未进入后续流程。"
                session.internal_flags.append("l1_security_exit_guard_rejected")
                return self._finish(
                    session,
                    reply=session.stopped_reason,
                    terminal=True,
                )
            waiting_for = (
                session.expected_input
                if session.expected_input != "auto"
                else "free_text"
            )
            return self._finish(
                session,
                reply=execution["user_response"],
                waiting_for=waiting_for,
            )
        l1_exit_valid = (
            isinstance(raw_execution, dict)
            and isinstance(raw_guard, dict)
            and execution.get("route") == "l2"
            and execution.get("terminal") is False
            and guard.get("status") == "pass"
            and guard.get("can_call_l2") is True
        )
        if not l1_exit_valid:
            session.route = "STOPPED"
            session.stopped_reason = "L1安全出口校验失败，当前消息未进入后续流程。"
            session.internal_flags.append("l1_exit_guard_rejected")
            return self._finish(
                session,
                reply=session.stopped_reason,
                terminal=True,
            )

        # 待人工复核只暂停下游生成，不能绕过新消息的 L1 安全检查。
        if session.route == "MANUAL_REVIEW":
            raw = session.l3_raw or {}
            resumed = (
                self._return_to_scan_after_rejection(session, raw["model_result"])
                if raw.get("candidate_generation_method") == "icd10_tree" else None
            )
            if resumed is None:
                return self._finish(
                    session,
                    reply="当前会话需要专业人员复核，自动流程已暂停。",
                    waiting_for="manual_review",
                )

        if session.route == "L3_PROCESSING":
            self._conversation_messages[session.session_id].pop()
            return self._finish(
                session, reply="画像已保存，请先重试诊断核对。", waiting_for=RETRY_ICD10_START,
            )

        if "icd10_tree_followup_pending" in session.internal_flags:
            return self._answer_icd10_tree(session, user_message)

        if session.route == "L4":
            return self._handle_l4(session, user_message)

        return self._handle_l2(session, user_message)

    def confirm_patient_profile(
        self,
        session_id: str,
        decision: ConfirmationDecision,
    ) -> OrchestrationOutcome:
        session = self.store.get(session_id)
        if session.route != "AWAITING_PATIENT_CONFIRMATION":
            raise ValueError("当前会话不在患者确认阶段")
        return self._apply_confirmation(session, decision)

    def resume_session(self, session_id: str) -> OrchestrationOutcome:
        session = self.store.get(session_id)
        if (
            session.route in {"L3_PROCESSING", "MANUAL_REVIEW"}
            and "icd10_tree_model_failure" in session.internal_flags
            and session.clinical_intake is not None
        ):
            bridge = self._icd10_tree_sessions.get(session_id)
            if bridge is not None and bridge.interrupted_task_id is not None:
                return self._start_icd10_tree(session, session.clinical_intake)
            return self._check_icd10_handoff(session, session.clinical_intake)
        if session.route != "PAUSED_BY_PATIENT":
            raise ValueError("当前会话没有被患者暂停")
        if session.l2_session_id is None:
            raise RuntimeError("暂停的访谈缺少 L2 会话")
        self.l2.resume_scan_interview(session.l2_session_id)
        session.route = "L2_INTERVIEW"
        session.expected_input = "free_text"
        return self._finish(
            session,
            reply="我们可以继续。你愿意从刚才的话题接着聊，还是想先说别的？",
            waiting_for="free_text",
        )

    def get_developer_profile_path(self, session_id: str) -> Path | None:
        """开发者专用入口；患者可见 outcome 永远不包含此路径。"""
        value = self.store.get(session_id).latest_developer_profile_path
        return Path(value) if value else None

    def get_session_snapshot(self, session_id: str) -> PipelineSession:
        """开发/测试专用只读快照。"""
        return self.store.snapshot(session_id)

    def export_session_state(self, session_id: str) -> dict[str, str]:
        session = self.store.get(session_id)
        fields = {
            "session": session.model_dump_json(),
            "route": session.route,
            "patient_ref": session.patient_ref or "",
            "created_at": session.created_at,
            "updated_at": session.updated_at,
            "conversation": json.dumps(
                self._conversation_messages.get(session_id, []), ensure_ascii=False,
            ),
        }
        l1 = snapshot_l1_session(session_id)
        if l1 is not None:
            fields["l1"] = l1.model_dump_json()
        if session.l2_session_id is not None:
            fields["l2"] = self.l2.store.get(session.l2_session_id).model_dump_json()
        if session.l4_session_id is not None:
            fields["l4"] = self.l4.store.get(session.l4_session_id).model_dump_json()
        bridge = self._icd10_tree_sessions.get(session_id)
        if bridge is not None and (
            "icd10_tree_followup_pending" in session.internal_flags or session.route == "L3_PROCESSING"
        ):
            fields["icd10"] = json.dumps(
                {"intake": bridge.intake, "state": bridge.session.state,
                 "interrupted_task_id": bridge.interrupted_task_id}, ensure_ascii=False,
            )
        return fields

    def import_session_state(self, fields: dict[str, str]) -> None:
        session = PipelineSession.model_validate_json(fields["session"])
        self._conversation_messages[session.session_id] = json.loads(
            fields.get("conversation", "[]"),
        )
        if "l1" in fields:
            restore_l1_session(L1SessionState.model_validate_json(fields["l1"]))
        if "l2" in fields:
            state = L2SessionState.model_validate_json(fields["l2"])
            if SCAN_INTERVIEW_FLAG not in state.flags:
                self._restore_retired_l2_route(session, state)
            self.l2.store.create(state)
        self.store.create(session)
        if "l4" in fields:
            self.l4.store.create(SessionData.model_validate_json(fields["l4"]))
        if "icd10" in fields and session.l2_session_id is not None:
            saved = json.loads(fields["icd10"])
            intake = ClinicalIntake.model_validate(saved["intake"])
            bridge = self.icd10_tree_factory(session.l2_session_id, intake)
            bridge.restore_progress(saved["state"], interrupted_task_id=saved.get("interrupted_task_id"))
            self._icd10_tree_sessions[session.session_id] = bridge

    @staticmethod
    def _restore_retired_l2_route(session: PipelineSession, state: L2SessionState) -> None:
        if session.route in {"L2_SCALE", "AWAITING_PATIENT_CONFIRMATION"}:
            session.route = "L2_INTERVIEW"
        if session.route in {"L2_INTERVIEW", "L1_SAFETY_ASSESSMENT", "PAUSED_BY_PATIENT"}:
            session.expected_input = "free_text"
            session.deferred_l2_reply = ""
            session.deferred_l2_expected_input = None
            session.patient_confirmation = None
            state.pending_scale_name = None
            state.current_stage = "engaging"
            state.flags.append(SCAN_INTERVIEW_FLAG)

    def release_session(self, session_id: str) -> None:
        self._conversation_messages.pop(session_id, None)
        reset_l1_session(session_id)
        self._icd10_tree_sessions.pop(session_id, None)
        try:
            session = self.store.get(session_id)
        except KeyError:
            return
        if session.l2_session_id is not None:
            self.l2.store.discard(session.l2_session_id)
        if session.l4_session_id is not None:
            self.l4.store.discard(session.l4_session_id)
        self.store.discard(session_id)

    def _l1_assessment_context(self, session: PipelineSession) -> dict[str, Any]:
        """提供编排器生成的可信上下文，不把L2输出当成患者消息。"""
        context: dict[str, Any] = {
            "route": session.route,
            "expected_input": session.expected_input,
        }
        if session.l2_session_id is None:
            return context
        try:
            l2_state = self.l2.get_session_snapshot(session.l2_session_id)
            context["l2_stage"] = l2_state.current_stage
        except (KeyError, ValueError):
            return context
        return context

    def _handle_l2(
        self,
        session: PipelineSession,
        user_message: str,
    ) -> OrchestrationOutcome:
        try:
            if session.l2_session_id is None:
                session.l2_session_id = self.l2.create_session(
                    safety_passport=session.l1_passport,
                    session_id=session.session_id,
                    prior_memory=session.prior_memory,
                )
            else:
                self.l2.update_safety_passport(
                    session.l2_session_id,
                    session.l1_passport or {},
                )
        except L2EntranceGuardError:
            session.route = "STOPPED"
            session.stopped_reason = "L1到L2的安全接口校验失败，当前消息未进入L2。"
            session.internal_flags.append("l2_entrance_guard_rejected")
            return self._finish(
                session,
                reply=session.stopped_reason,
                terminal=True,
            )

        result = self.dialogue.handle_message(
            session.l2_session_id,
            user_message,
            expected_input=session.expected_input,
            message_id=str((session.l1_passport or {}).get("message_id") or ""),
        )
        if result.error_code == "L2_MODEL_OUTPUT_INVALID":
            self._conversation_messages[session.session_id].pop()
            return self._finish(session, reply=result.reply, waiting_for=RETRY_SCAN_MESSAGE)
        if result.error_code == "L2_MODEL_UNAVAILABLE":
            return self._stop_l2_model_failure(session, result.reply)
        if not result.accepted:
            return self._finish(
                session,
                reply=result.reply,
                waiting_for=result.awaiting or session.expected_input,
            )
        if result.l2_turn is not None and result.l2_turn.transition_reason in {"scan_complete", "scan_handoff"}:
            session.clinical_intake = self.l2.build_clinical_intake(session.l2_session_id)
        if result.confirmation_decision == "pause":
            session.route = "PAUSED_BY_PATIENT"
            return self._finish(session, reply=result.reply, waiting_for="resume")

        if result.l2_turn is not None and result.l2_turn.transition_reason == "scan_handoff":
            return self._check_icd10_handoff(session, session.clinical_intake)

        session.route = "L2_INTERVIEW"
        session.expected_input = "free_text"
        return self._finish(session, reply=result.reply, waiting_for="free_text")


    def _check_icd10_handoff(
        self,
        session: PipelineSession,
        intake: ClinicalIntake,
    ) -> OrchestrationOutcome:
        try:
            self.l2_to_l3.assert_valid(intake)
        except ValueError:
            session.route = "RETURN_TO_L2"
            session.expected_input = "free_text"
            session.internal_flags.append("l2_to_l3_guard_rejected")
            return self._finish(
                session,
                reply="患者画像还没有通过完整性检查，需要继续补充信息。",
                waiting_for="free_text",
            )

        return self._start_icd10_tree(session, intake)

    def _default_icd10_tree(self, session_id: str, intake: ClinicalIntake):
        from orchestration.icd10_followup import ICD10FollowUpSession

        return ICD10FollowUpSession(self.l2, session_id, intake)

    def _start_icd10_tree(self, session: PipelineSession, intake: ClinicalIntake) -> OrchestrationOutcome:
        if session.l2_session_id is None:
            raise RuntimeError("决策树缺少 L2 会话")
        state = self.l2.get_session_snapshot(session.l2_session_id)
        if not any(m.get("role") == "patient" and str(m.get("text") or "").strip() for m in state.messages):
            session.route = "MANUAL_REVIEW"
            return self._finish(session, reply="缺少可核对的患者陈述，请由专业人员复核。", waiting_for="manual_review")
        try:
            bridge = self._icd10_tree_sessions.get(session.session_id)
            if bridge is None or "icd10_tree_model_failure" not in session.internal_flags:
                bridge = self.icd10_tree_factory(session.l2_session_id, intake)
                self._icd10_tree_sessions[session.session_id] = bridge
            if bridge.interrupted_task_id is not None:
                result = bridge.resume_answer()
                session.clinical_intake = self.l2.build_clinical_intake(session.l2_session_id)
            else:
                result = bridge.start()
        except Exception as exc:
            logging.getLogger(__name__).warning("ICD-10 start failed: %s", type(exc).__name__)
            return self._retry_icd10_check(
                session, reply="访谈记录已保存。诊断核对暂时中断，可以点击「重试诊断核对」继续。",
            )
        if "icd10_tree_model_failure" in session.internal_flags:
            session.internal_flags.remove("icd10_tree_model_failure")
        return self._route_icd10_tree(session, result)

    def _retry_icd10_check(self, session: PipelineSession, *, reply: str) -> OrchestrationOutcome:
        session.route = "L3_PROCESSING"
        if "icd10_tree_model_failure" not in session.internal_flags:
            session.internal_flags.append("icd10_tree_model_failure")
        return self._finish(session, reply=reply, waiting_for="retry_diagnostic_check")

    def _answer_icd10_tree(self, session: PipelineSession, message: str) -> OrchestrationOutcome:
        bridge = self._icd10_tree_sessions.get(session.session_id)
        if bridge is None or session.l2_session_id is None:
            session.route = "MANUAL_REVIEW"
            return self._finish(session, reply="上次核对的进度不可用，请由专业人员继续。", waiting_for="manual_review")
        try:
            self.l2.update_safety_passport(session.l2_session_id, session.l1_passport or {})
            result = bridge.answer(message, message_id=str((session.l1_passport or {}).get("message_id") or ""))
        except L2EntranceGuardError:
            session.route = "STOPPED"
            session.stopped_reason = "L1到L2的安全接口校验失败，当前消息未进入L2。"
            return self._finish(session, reply=session.stopped_reason, terminal=True)
        except ICD10ModelUnavailable as exc:
            logging.getLogger(__name__).warning("ICD-10 follow-up temporarily unavailable: %s", exc)
            session.clinical_intake = self.l2.build_clinical_intake(session.l2_session_id)
            return self._retry_icd10_check(
                session, reply="刚才的回答已保存。诊断核对服务暂时未响应，可以点击「重试诊断核对」继续。",
            )
        except Exception as exc:
            logging.getLogger(__name__).warning("ICD-10 follow-up failed: %s", type(exc).__name__)
            session.route = "RETURN_TO_L2"
            session.internal_flags.append("icd10_tree_followup_failure")
            self._conversation_messages[session.session_id].pop()
            question = session.l3_raw["model_result"]["pending"]["question"]
            return self._finish(
                session,
                reply=f"这条回答暂时未能核对，请重发或补充。\n\n{question}",
                waiting_for=RETRY_ICD10_FOLLOWUP,
            )
        session.clinical_intake = self.l2.build_clinical_intake(session.l2_session_id)
        return self._route_icd10_tree(session, result)

    def _route_icd10_tree(self, session: PipelineSession, result: dict[str, Any]) -> OrchestrationOutcome:
        status = result.get("status")
        if status == "l2_rejected":
            session.route = "RETURN_TO_L2"
            return self._finish(session, reply="这条信息尚未完成安全核验，请稍后再试。", waiting_for="free_text")
        session.l3_raw = {"candidate_generation_method": "icd10_tree", "model_result": result}
        if status == "awaiting_patient":
            if "icd10_tree_followup_pending" not in session.internal_flags:
                session.internal_flags.append("icd10_tree_followup_pending")
            if session.clinical_intake is not None and session.clinical_intake.scan_profile is not None:
                session.clinical_intake = self.l2.build_clinical_intake(session.l2_session_id)
            elif session.l2_session_id is not None:
                session.clinical_intake = self.l2.confirm_profile(session.l2_session_id, "revise")
            session.route = "RETURN_TO_L2"
            session.expected_input = "free_text"
            return self._finish(session, reply=result["pending"]["question"], waiting_for="free_text")
        session.internal_flags = [f for f in session.internal_flags if f != "icd10_tree_followup_pending"]
        reply = self._return_to_scan_after_rejection(session, result)
        if reply is not None:
            return self._finish(session, reply=reply, waiting_for="free_text")
        if status == "patient_declined_or_paused":
            state = self.l2.get_session_snapshot(session.l2_session_id) if session.l2_session_id else None
            if state and state.confirmation_status == "paused":
                session.route = "PAUSED_BY_PATIENT"
                return self._finish(session, reply="好的，先暂停补充。", waiting_for="resume")
            session.route = "MANUAL_REVIEW"
            return self._finish(session, reply="好的，不再追问这一问题，后续可由专业人员协助。", waiting_for="manual_review")
        session.route = "MANUAL_REVIEW"
        session.internal_flags.append("icd10_tree_" + ("completed" if status == "completed" else "unresolved"))
        # ICD-10 candidates and their evidence are handed to manual review.
        return self._finish(session, reply="信息已记录，接下来需要专业人员进一步核对。", waiting_for="manual_review")

    def _return_to_scan_after_rejection(self, session: PipelineSession, result: dict[str, Any]) -> str | None:
        if result.get("status") != "completed" or result.get("candidates") or session.l2_session_id is None:
            return None

        answers_by_tree: dict[str, set[str]] = defaultdict(set)
        for target in result.get("other_outcomes", ()):
            answers_by_tree[target["tree_id"]].add(target["answer"])
        rejected = set((result.get("handoff") or {}).get("rejected_entries", ()))
        rejected.update(tree for tree, answers in answers_by_tree.items() if answers == {"no"})
        rejected.update(row["entry_id"] for row in result.get("screening", ()) if row["answer"] == "no")
        if not rejected:
            return None

        reply = self.l2.continue_with_other_directions(session.l2_session_id, rejected)
        if reply is not None:
            self._icd10_tree_sessions.pop(session.session_id, None)
            session.clinical_intake = self.l2.build_clinical_intake(session.l2_session_id)
            session.route = "L2_INTERVIEW"
            session.expected_input = "free_text"
            session.internal_flags.append("icd10_tree_returned_to_scan")
        return reply

    def submit_icd10_review(
        self, session_id: str, review: ICD10ClinicalReview,
    ) -> OrchestrationOutcome:
        """Trusted application entry point for clinical review, separate from patient messages."""
        from layers.layer3.diagnosis.icd10_report import build_icd10_report
        from layers.layer3.output_validator import L3OutputValidator

        session = self.store.get(session_id)
        result = session.l3_raw or {}
        if (session.route != "MANUAL_REVIEW" or session.clinical_intake is None
                or result.get("candidate_generation_method") != "icd10_tree"
                or result["model_result"].get("status") != "completed"):
            raise ValueError("只有已完成 ICD-10 候选生成、正在等待人工复核的会话可提交")
        handoff = result["model_result"].get("handoff")
        if handoff is not None and handoff["status"] != "passed":
            raise ValueError("候选复核要求本次会话已通过必需条件交接校验")
        passport = session.l1_passport or {}
        if (passport.get("risk_level", 3) >= 3 or passport.get("crisis_flag")
                or passport.get("safety_flag") == "block"
                or (passport.get("execution") or {}).get("route") != "l2"
                or (passport.get("execution") or {}).get("terminal") is not False
                or (passport.get("guard") or {}).get("status") != "pass"
                or (passport.get("guard") or {}).get("can_call_l2") is not True):
            raise ValueError("当前 L1 安全状态不允许进入 L4")

        review = ICD10ClinicalReview.model_validate(review)
        tree_result = result["model_result"]
        raw = build_icd10_report(tree_result, review)
        raw["l3_validation"] = L3OutputValidator().validate(raw, icd10_result=tree_result)
        report = DiagnosticReport.model_validate(raw)
        L3ToL4Gate().assert_valid(report)
        profile = self.l2_to_l3.serialize_profile(session.clinical_intake)
        return self._start_l4(session, report, profile=profile, treatment_plan=review.therapy)

    def _apply_confirmation(
        self,
        session: PipelineSession,
        decision: ConfirmationDecision,
    ) -> OrchestrationOutcome:
        if session.l2_session_id is None:
            raise RuntimeError("患者确认阶段缺少 L2 会话")
        intake = self.l2.confirm_profile(session.l2_session_id, decision)
        session.clinical_intake = intake
        if decision == "pause":
            session.route = "PAUSED_BY_PATIENT"
            return self._finish(
                session,
                reply="好的，流程已经暂停，不会进入下一阶段。",
                waiting_for="resume",
            )
        if decision == "revise":
            session.route = "L2_INTERVIEW"
            session.expected_input = "free_text"
            return self._finish(
                session,
                reply="请告诉我哪些信息需要修改，以及更准确的情况是什么。",
                waiting_for="free_text",
            )

        if intake.patient_confirmation != "confirmed":
            session.route = "L2_INTERVIEW"
            session.expected_input = "free_text"
            return self._finish(
                session,
                reply="画像仍有信息需要补充，暂时不会进入下一层。",
                waiting_for="free_text",
            )
        return self._check_icd10_handoff(session, intake)

    def _start_l4(
        self,
        session: PipelineSession,
        report: DiagnosticReport,
        *,
        profile: dict | None = None,
        treatment_plan: RecommendedTherapy | None = None,
    ) -> OrchestrationOutcome:
        passport = session.l1_passport or {}
        session.l4_session_id = self.l4.create_session(SessionRequest(
            session_id=session.session_id,
            report=report,
            profile=profile or {},
            treatment_plan=treatment_plan,
            safety=SafetyPassport(
                risk_level=passport.get("risk_level", 1),
                sensitive_topics=passport.get("sensitive_topics", []),
                flags=passport.get("flags", []),
            ),
        ))
        session.diagnostic_report = report
        anchor = self.l4.store.get(session.l4_session_id).instructions().L2
        session.l4_treatment_plan = RecommendedTherapy(
            primary=anchor.therapy_type, addon=anchor.plugins,
            plugin_triggers=anchor.plugin_triggers, strategy_adjustments=anchor.strategy_adjustments,
            contraindications=anchor.contraindications,
        )
        session.route = "L4"
        return self._finish(
            session,
            reply="谢谢你的确认。接下来我们会围绕你最希望改善的方面继续交流。",
            waiting_for="patient_message",
        )

    def _handle_l4(
        self,
        session: PipelineSession,
        user_message: str,
    ) -> OrchestrationOutcome:
        if session.l4_session_id is None:
            raise RuntimeError("L4 路由缺少 L4 会话")
        passport = session.l1_passport or {}
        try:
            outcome = self.l4.run_turn(session.l4_session_id, user_message, safety=passport)
        except TreatmentPlanningUnavailable:
            session.internal_flags.append("l4_turn_planning_failed")
            return self._finish(session, reply="治疗指令模型不可用或指令未通过校验，本轮未进入治疗生成，请稍后重试。", waiting_for="patient_message")
        self._note_treatment_turn(session, outcome)
        if outcome.fallback_used:
            session.route = "MANUAL_REVIEW"
            session.internal_flags.append("l5_manual_review_required")
            # 仅保留在内部会话中，不将审核意见和治疗指令发给患者。
            session.pending_l5_review = outcome.model_dump(mode="json")
            return self._finish(
                session,
                reply="本轮回复多次未通过审核，自动治疗已暂停，需要专业人员复核后再继续。",
                waiting_for="manual_review",
            )
        return self._finish(
            session,
            reply=outcome.reply,
            waiting_for="patient_message",
        )

    # ------------------------------------------------------------------
    # 第五层：周期汇总与 Memory
    # ------------------------------------------------------------------
    def end_session(
        self,
        session_id: str,
        *,
        reason: TerminationReason = "patient_exit",
        detail: str = "",
    ) -> OrchestrationOutcome:
        """显式结束一期诊疗：生成汇总、写入数据库与外部文档。"""
        session = self.store.get(session_id)
        if session.route == "STOPPED":
            reason, detail = self._termination_for(session)
        else:
            session.route = "ENDED"
            session.expected_input = "auto"
            session.stopped_reason = ""
        self._record_episode(session, termination=reason, detail=detail, require_saved=True)
        session.route = "ENDED"
        session.expected_input = "auto"
        session.stopped_reason = ""
        return self._finish(
            session,
            reply=(
                "本次诊疗周期已经结束，总结已保存，供下一期使用。"
                if session.episode_recorded else "本次诊疗周期已经结束。"
            ),
            terminal=True,
        )

    def get_episode_summary(self, session_id: str) -> EpisodeSummary | None:
        """读取某一期的第五层汇总（开发者/接口层使用，不进入患者可见回复）。"""
        return self.memory.get_by_session(session_id)

    def list_patient_episodes(
        self, patient_ref: str, limit: int | None = None
    ) -> list[EpisodeSummary]:
        return self.memory.list_episodes(patient_ref, limit=limit)

    def get_memory_recall(self, patient_ref: str) -> MemoryRecall:
        return self.memory.recall(patient_ref)

    def get_memory_document_path(self, session_id: str) -> Path | None:
        """开发者专用入口；患者可见 outcome 永远不包含此路径。"""
        value = self.store.get(session_id).memory_document_path
        return Path(value) if value else None

    def get_patient_ref(self, session_id: str) -> str:
        return self.store.get(session_id).patient_ref or ""

    def recent_patient_conversation(self, session_id: str, *, limit: int) -> list[dict[str, str]]:
        return [
            {"role": message["role"], "text": message["text"]}
            for message in self._conversation_messages.get(session_id, [])[-limit:]
        ]

    @staticmethod
    def _note_safety(session: PipelineSession, passport: dict[str, Any]) -> None:
        if not isinstance(passport, dict):
            return
        session.safety_events.append({
            "message_id": str(passport.get("message_id") or ""),
            "risk_level": passport.get("risk_level"),
            "safety_flag": passport.get("safety_flag"),
            "crisis_flag": bool(passport.get("crisis_flag")),
            "sensitive_topics": list(passport.get("sensitive_topics") or []),
            "flags": [str(item) for item in passport.get("flags") or []],
            "decision_path": str(passport.get("decision_path") or ""),
        })

    @staticmethod
    def _note_treatment_turn(session: PipelineSession, outcome: TurnOutcome) -> None:
        number = len(session.l4_turns) + 1
        turn = outcome.l5_context.instructions.L3
        session.l4_turns.append({
            "turn_number": number,
            "goal": str(getattr(turn, "goal", "")),
            "technique": str(getattr(turn, "technique", "")),
            "substage": str(getattr(outcome, "l4_substage", "")),
            "fallback": bool(getattr(outcome, "fallback_used", False)),
            "manual_review": bool(getattr(outcome, "fallback_used", False)),
        })
        reviews = list(getattr(outcome, "review_history", []) or [])
        fail_reasons = [
            str(getattr(item, "fail_reason", "") or "")
            for item in reviews
            if not getattr(item, "passed", False)
        ]
        session.l5_reviews.append({
            "turn_number": number,
            "reviewed": bool(reviews),
            "passed": bool(reviews) and bool(reviews[-1].passed) and not outcome.fallback_used,
            "fallback": bool(getattr(outcome, "fallback_used", False)),
            "fail_reasons": [item for item in fail_reasons if item.strip()][:3],
        })

    @staticmethod
    def _termination_for(session: PipelineSession) -> tuple[TerminationReason, str]:
        passport = session.l1_passport or {}
        flags = set(session.internal_flags)
        if (
            passport.get("crisis_flag")
            or passport.get("safety_flag") == "block"
            or (passport.get("risk_level") or 0) >= 3
        ):
            return "safety_stop", session.stopped_reason
        if passport.get("status") == "error" or flags & {"l2_model_unavailable", "l2_model_output_invalid"}:
            return "model_error", session.stopped_reason
        return "aborted", session.stopped_reason

    def _record_episode(
        self,
        session: PipelineSession,
        *,
        termination: TerminationReason,
        detail: str = "",
        require_saved: bool = False,
        referral_messages: list[dict[str, str]] | None = None,
    ) -> None:
        if session.episode_recorded and referral_messages is None:
            return
        try:
            record = self.memory.record(
                session, termination=termination, termination_detail=detail,
                referral_messages=referral_messages,
            )
        except Exception as exc:  # 汇总失败不能改变会话结论
            session.internal_flags.append(f"memory_record_failed:{type(exc).__name__}")
            if require_saved:
                raise MemoryStoreError("疗程总结保存失败。") from exc
            return
        if record is None:
            return
        session.episode_recorded = True
        session.cycle_index = record.summary.cycle_index
        session.episode_summary_id = record.summary.episode_id
        session.memory_document_path = (
            record.document_paths[0] if record.document_paths else None
        )

    def _stop_l2_model_failure(self, session: PipelineSession, reply: str) -> OrchestrationOutcome:
        session.route = "STOPPED"
        session.stopped_reason = reply
        session.internal_flags.append("l2_model_unavailable")
        return self._finish(session, reply=reply, terminal=True)

    def save_safety_referral(self, session_id: str) -> bool:
        session = self.store.get(session_id)
        if session.route != "L1_SAFETY_HOLD":
            raise ValueError("当前会话未进入安全转介。")
        self._record_episode(
            session, termination="safety_stop",
            detail=str((session.l1_passport or {}).get("summary") or "L1安全评估要求转介"),
            referral_messages=self._conversation_messages.get(session_id, []),
        )
        if not self.memory.enabled:
            return False
        try:
            return self.memory.store.get_referral(session_id) is not None
        except Exception:
            return False

    def _finish(
        self,
        session: PipelineSession,
        *,
        reply: str,
        waiting_for: str | None = None,
        terminal: bool = False,
        confirmation: PatientConfirmation | None = None,
    ) -> OrchestrationOutcome:
        self._conversation_messages.setdefault(session.session_id, []).append({
            "role": "system", "text": reply,
            "message_id": uuid.uuid4().hex, "ts": utc_now(),
        })
        if session.route == "L1_SAFETY_HOLD":
            self.save_safety_referral(session.session_id)
        if terminal and session.route == "STOPPED":
            termination, detail = self._termination_for(session)
            self._record_episode(session, termination=termination, detail=detail)
        session.touch()
        try:
            session.latest_developer_profile_path = str(
                self.profile_renderer.render(session)
            )
        except Exception as exc:
            session.internal_flags.append(
                f"developer_profile_render_failed:{type(exc).__name__}"
            )
        return OrchestrationOutcome(
            session_id=session.session_id,
            route=session.route,
            reply=reply,
            waiting_for=waiting_for,
            terminal=terminal,
            confirmation=confirmation,
        )
