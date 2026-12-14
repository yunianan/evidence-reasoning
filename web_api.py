"""面向本地网页的五层会话 HTTP 入口。"""

from _thread import LockType
from contextlib import contextmanager
import re
import sqlite3
from threading import Lock
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Body, Cookie, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from layers.layer4.schemas.l3_report import ICD10ClinicalReview
from main import configure_api, create_pipeline
from memory import MemoryStoreError
from orchestration import FiveLayerOrchestrator
from orchestration.redis_memory import RedisSessionMemory, SessionBusy, SessionExpired
from orchestration.schemas import (
    RETRY_ICD10_FOLLOWUP,
    RETRY_ICD10_START,
    RETRY_L1_MESSAGE,
    RETRY_SCAN_MESSAGE,
    OrchestrationOutcome,
    PatientConfirmation,
    PipelineRoute,
)
from patient_presentation.review_profile import review_profile


PHASE_LABELS = {
    "L1_SAFETY_ASSESSMENT": "安全评估",
    "L1_SAFETY_HOLD": "安全支持",
    "AWAITING_PATIENT_CONFIRMATION": "画像确认",
    "RETURN_TO_L2": "补充评估",
    "L3_PROCESSING": "诊断核对待重试",
    "PAUSED_BY_PATIENT": "会话已暂停",
    "MANUAL_REVIEW": "等待专业复核",
    "L4": "治疗对话",
    "STOPPED": "会话已结束",
    "ENDED": "疗程已结束",
}

PATIENT_STAGES = {
    "L1_SAFETY_ASSESSMENT": "safety_assessment",
    "L1_SAFETY_HOLD": "safety_referral",
    "RETURN_TO_L2": "follow_up",
    "L3_PROCESSING": "diagnosis_retry",
    "AWAITING_PATIENT_CONFIRMATION": "profile_confirmation",
    "PAUSED_BY_PATIENT": "paused",
    "MANUAL_REVIEW": "review",
    "L4": "treatment",
    "STOPPED": "stopped",
    "ENDED": "ended",
}


PatientReply = dict[str, str | bool | PatientConfirmation | dict[str, object] | None]
SafetyStage = Literal["assessment", "urgent_referral", "professional_referral"]
PATIENT_COOKIE = "episode_patient"


def patient_reply(
    outcome: OrchestrationOutcome, safety: SafetyStage | None = None,
    referral_saved: bool = False,
) -> PatientReply:
    paused = outcome.route == "PAUSED_BY_PATIENT"
    return {
        "session_id": outcome.session_id,
        "reply": outcome.reply,
        "phase": PHASE_LABELS.get(outcome.route, "访谈评估"),
        "stage": PATIENT_STAGES.get(outcome.route, "interview"),
        "input_disabled": outcome.terminal or paused or outcome.route in {"L1_SAFETY_HOLD", "L3_PROCESSING"},
        "paused": paused,
        "confirmation": outcome.confirmation,
        "safety": safety,
        # 兼容可选量表卡。当前 SCAN 访谈走文本，不签发量表题。
        "scale": None,
        "referral_saved": referral_saved,
    }


def patient_safety(
    route: PipelineRoute, passport: dict, waiting_for: str | None = None,
) -> SafetyStage | None:
    waiting_for = waiting_for or (passport.get("execution") or {}).get("waiting_for")
    if route == "L1_SAFETY_HOLD":
        if waiting_for == "professional_handoff" or passport.get("decision_path") == "safety_pause":
            return "professional_referral"
        return "urgent_referral"
    if route == "L1_SAFETY_ASSESSMENT":
        asq = (passport.get("structured_labels") or {}).get("asq") or {}
        if (
            asq.get("trigger") == "signal"
            or any(answer is True for answer in (asq.get("answers") or {}).values())
            or waiting_for in {"bssa_answer", "safety_plan_answer"}
        ):
            return "assessment"
    return None


def create_app(
    pipeline: FiveLayerOrchestrator | None = None,
    *,
    redis_memory: RedisSessionMemory | None = None,
) -> FastAPI:
    if pipeline is None:
        configure_api(interactive=False)
        pipeline = create_pipeline()
    if redis_memory is None:
        redis_memory = RedisSessionMemory.from_env()
    app = FastAPI(title="五层循证诊疗 · 会话接口")
    session_locks: dict[str, LockType] = {}

    def browser_patient(
        browser_ref: Annotated[str | None, Cookie(alias=PATIENT_COOKIE)] = None,
    ) -> str:
        if browser_ref is None or re.fullmatch(r"[0-9a-f]{32}", browser_ref) is None:
            raise SessionExpired
        return f"browser-{browser_ref}"

    def build_reply(
        outcome: OrchestrationOutcome, safety: SafetyStage | None = None,
    ) -> PatientReply:
        referral_saved = False
        if outcome.route == "L1_SAFETY_HOLD" and pipeline.memory.enabled:
            try:
                referral_saved = pipeline.memory.store.get_referral(outcome.session_id) is not None
            except (MemoryStoreError, sqlite3.Error):
                pass
        return patient_reply(outcome, safety, referral_saved=referral_saved)

    def archived_referral(session_id: str, patient_ref: str) -> dict | None:
        if not pipeline.memory.enabled:
            return None
        try:
            archived = pipeline.memory.store.get_referral(session_id)
        except (MemoryStoreError, sqlite3.Error):
            return None
        if archived is not None and archived["patient_ref"] != patient_ref:
            raise SessionExpired
        return archived

    @app.exception_handler(RedisError)
    def redis_unavailable(_request: Request, _exc: RedisError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "短期记忆服务暂不可用，请稍后重试。"})

    @app.exception_handler(SessionExpired)
    def session_expired(_request: Request, _exc: SessionExpired) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": "会话不存在或已过期。"})

    @app.exception_handler(SessionBusy)
    def session_busy(_request: Request, _exc: SessionBusy) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": "该会话正在处理另一条请求，请稍后重试。"})

    @contextmanager
    def session_turn(session_id: str, *, patient_ref: str | None = None):
        if redis_memory is not None:
            if re.fullmatch(r"[0-9a-f]{32}", session_id) is None:
                raise SessionExpired
            with redis_memory.turn(pipeline, session_id, patient_ref=patient_ref) as save:
                yield save
            return
        lock = session_locks.get(session_id)
        if lock is None:
            raise SessionExpired
        with lock:
            if patient_ref is not None and pipeline.get_patient_ref(session_id) != patient_ref:
                raise SessionExpired
            yield lambda _messages: None

    @app.post("/v1/session", status_code=201)
    def start_session(
        response: Response,
        browser_ref: Annotated[str | None, Cookie(alias=PATIENT_COOKIE)] = None,
    ) -> PatientReply:
        if browser_ref is None or re.fullmatch(r"[0-9a-f]{32}", browser_ref) is None:
            browser_ref = uuid4().hex
        patient_ref = f"browser-{browser_ref}"
        if redis_memory is None:
            outcome = pipeline.create_session(patient_ref=patient_ref)
            session_locks[outcome.session_id] = Lock()
        else:
            session_id = uuid4().hex
            try:
                outcome = pipeline.create_session(session_id=session_id, patient_ref=patient_ref)
                redis_memory.start(pipeline, session_id, outcome.reply)
            finally:
                pipeline.release_session(session_id)
        response.set_cookie(
            PATIENT_COOKIE, browser_ref, max_age=365 * 24 * 60 * 60,
            path="/v1/session", httponly=True, samesite="strict",
        )
        return patient_reply(outcome)

    @app.post("/v1/message")
    def send_message(
        session_id: Annotated[str, Body(min_length=1)],
        text: Annotated[str, Body(min_length=1)],
    ) -> PatientReply:
        text = text.strip()
        if not text:
            raise HTTPException(status_code=422, detail="请输入消息。")
        with session_turn(session_id) as save:
            outcome = pipeline.handle_message(session_id, text)
            passport = (
                pipeline.get_session_snapshot(session_id).l1_passport or {}
                if outcome.route in {"L1_SAFETY_ASSESSMENT", "L1_SAFETY_HOLD"}
                else {}
            )
            safety = patient_safety(outcome.route, passport, outcome.waiting_for)
            reply = build_reply(outcome, safety)
            assistant = ("system", outcome.reply)
            if outcome.waiting_for in {RETRY_L1_MESSAGE, RETRY_SCAN_MESSAGE, RETRY_ICD10_FOLLOWUP, RETRY_ICD10_START}:
                reply["message_accepted"] = False
                save((assistant,))
            else:
                save((("patient", text), assistant))
        return reply

    @app.get("/v1/session/{session_id}")
    def session_snapshot(
        session_id: str,
        response: Response,
        browser_ref: Annotated[str | None, Cookie(alias=PATIENT_COOKIE)] = None,
    ) -> dict[str, PatientReply | list[dict[str, str]]]:
        if (
            browser_ref is None
            or re.fullmatch(r"[0-9a-f]{32}", browser_ref) is None
            or re.fullmatch(r"[0-9a-f]{32}", session_id) is None
        ):
            raise SessionExpired
        patient_ref = f"browser-{browser_ref}"
        try:
            with session_turn(session_id, patient_ref=patient_ref):
                session = pipeline.get_session_snapshot(session_id)
                messages = pipeline.recent_patient_conversation(session_id, limit=100)
                route = session.route
                passport = session.l1_passport or {}
                confirmation = session.patient_confirmation if route == "AWAITING_PATIENT_CONFIRMATION" else None
                saved = (
                    route == "L1_SAFETY_HOLD" and archived_referral(session_id, patient_ref) is not None
                )
        except SessionExpired:
            archived = archived_referral(session_id, patient_ref)
            if archived is None:
                raise
            messages = [
                {"role": message["role"], "text": message["text"]}
                for message in archived["messages"][-100:]
            ]
            route = "L1_SAFETY_HOLD"
            passport = archived["safety_passport"]
            confirmation = None
            saved = True
        last_reply = next(
            (message["text"] for message in reversed(messages) if message["role"] == "system"),
            "",
        )
        outcome = OrchestrationOutcome(
            session_id=session_id, route=route, reply=last_reply,
            terminal=route in {"STOPPED", "ENDED"}, confirmation=confirmation,
        )
        status = patient_reply(outcome, patient_safety(route, passport), referral_saved=saved)
        response.headers["Cache-Control"] = "no-store"
        return {"status": status, "messages": messages}

    @app.get("/v1/session/{session_id}/messages")
    def recent_messages(
        session_id: str,
        response: Response,
        browser_ref: Annotated[str | None, Cookie(alias=PATIENT_COOKIE)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> list[dict[str, str]]:
        if (
            browser_ref is None
            or re.fullmatch(r"[0-9a-f]{32}", browser_ref) is None
            or re.fullmatch(r"[0-9a-f]{32}", session_id) is None
        ):
            raise SessionExpired
        response.headers["Cache-Control"] = "no-store"
        archived = archived_referral(session_id, f"browser-{browser_ref}")
        if archived is not None:
            return [
                {"role": message["role"], "text": message["text"]}
                for message in archived["messages"][-limit:]
            ]
        if redis_memory is None:
            raise HTTPException(status_code=503, detail="短期记忆服务未启用。")
        return redis_memory.recent(session_id, f"browser-{browser_ref}", limit)

    @app.get("/v1/session/{session_id}/profile")
    def get_review_profile(
        session_id: str, response: Response, patient_ref: Annotated[str, Depends(browser_patient)],
    ) -> dict:
        with session_turn(session_id, patient_ref=patient_ref):
            session = pipeline.get_session_snapshot(session_id)
            intake = (
                pipeline.l2.build_clinical_intake(session.l2_session_id)
                if session.l2_session_id is not None else session.clinical_intake
            )
            result = review_profile(session, intake)
            result["phase"] = PHASE_LABELS.get(session.route, "访谈评估")
        response.headers["Cache-Control"] = "no-store"
        return result

    @app.post("/v1/session/{session_id}/review")
    def submit_review(
        session_id: str,
        response: Response,
        patient_ref: Annotated[str, Depends(browser_patient)],
        review: ICD10ClinicalReview,
        snapshot_updated_at: Annotated[str, Body(min_length=1)],
    ) -> PatientReply:
        with session_turn(session_id, patient_ref=patient_ref) as save:
            session = pipeline.get_session_snapshot(session_id)
            if session.updated_at != snapshot_updated_at:
                raise HTTPException(status_code=409, detail="会话材料已更新，请刷新画像后重新核对。")
            try:
                outcome = pipeline.submit_icd10_review(session_id, review)
            except ValueError as exc:
                raise HTTPException(
                    status_code=409, detail="当前会话或复核内容未通过下游放行校验。",
                ) from exc
            save((("system", outcome.reply),))
        response.headers["Cache-Control"] = "no-store"
        return build_reply(outcome)

    @app.post("/v1/session/{session_id}/save-referral")
    def save_referral(session_id: str) -> dict[str, bool]:
        with session_turn(session_id) as save:
            try:
                saved = pipeline.save_safety_referral(session_id)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail="当前会话未进入安全转介。") from exc
            save(())
            if not saved:
                raise HTTPException(status_code=503, detail="对话记录保存失败，请重试。")
        return {"saved": True}

    @app.post("/v1/session/{session_id}/resume")
    def resume_session(session_id: str, patient_ref: Annotated[str, Depends(browser_patient)]) -> PatientReply:
        with session_turn(session_id, patient_ref=patient_ref) as save:
            try:
                outcome = pipeline.resume_session(session_id)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail="当前会话无法恢复。") from exc
            reply = build_reply(outcome)
            save((("system", outcome.reply),))
        return reply

    @app.post("/v1/session/{session_id}/end")
    def end_session(session_id: str) -> PatientReply:
        with session_turn(session_id) as save:
            if pipeline.get_session_snapshot(session_id).route == "L1_SAFETY_HOLD":
                raise HTTPException(status_code=409, detail="当前会话正在等待安全转介。")
            try:
                outcome = pipeline.end_session(session_id, detail="网页结束本期")
            except MemoryStoreError as exc:
                save(())
                raise HTTPException(status_code=503, detail="疗程总结保存失败，请重试。") from exc
            reply = build_reply(outcome)
            save((("system", outcome.reply),))
        return reply

    return app
