"""Bind the standalone ICD-10 session to L1-screened L2 patient evidence."""

import os
from copy import deepcopy
from functools import partial
from uuid import uuid4

from layers.layer2.evidence import EvidenceRegistry
from layers.layer2.profile.builder import build_clinical_intake
from layers.layer2.schemas import ClinicalIntake, ProfileFact
from shared.clinical_contract import follow_up_task
from shared.clinical_profile import scan_anchored_directions, scan_handoff_directions
from shared.llm_client import get_api_key, get_base_url, get_model


from icd10_tree import Session, build_catalog
from icd10_tree.transport import APIJudge, ICD10ModelUnavailable


SCAN_SKIPPED_NODES = {
    "depression_interest": "depression.core_2",
    "depression_energy": "depression.core_3",
    "mania_history": "depression.no_mania",
    "ocd_resistance": "ocd.resist",
    "panic": "panic.episode_groups",
    "ptsd_avoidance": "ptsd.avoidance",
    "ptsd_memory": "ptsd.amnesia",
    "ptsd_reexperience": "ptsd.reliving",
    "social_reaction": "social.fear",
    "social_avoidance": "social.avoid",
}


class ICD10FollowUpSession:
    def __init__(self, l2_service, session_id: str, intake: ClinicalIntake):
        self.l2 = l2_service
        self.session_id = session_id
        self.intake = intake.model_dump(mode="json")
        self.interrupted_task_id: str | None = None
        shared_base_url = get_base_url()
        base_url = (os.getenv("ICD10_BASE_URL") or shared_base_url).strip().rstrip("/")
        api_key = os.getenv("ICD10_API_KEY") or (get_api_key() if base_url == shared_base_url else "")
        model = os.getenv("ICD10_MODEL") or get_model()
        self.judge = APIJudge(api_key=api_key, base_url=base_url, model=model)
        entries = None
        if intake.scan_profile is not None:
            # Restored trees keep their original scope. New handoffs pass the L2 exit guard first.
            entries = (scan_handoff_directions(intake.scan_profile, intake.flags)
                       or scan_anchored_directions(intake.scan_profile, intake.flags))
        self.session = Session(build_catalog(), entry_ids=entries, retry_invalid_judgments=True)
        self.session.require_handoff_evidence()
        self.deferred_nodes = set()
        if intake.scan_profile is not None:
            self.deferred_nodes.add("depression.additional_3")
            self.deferred_nodes.update(
                SCAN_SKIPPED_NODES[field.field]
                for direction in intake.scan_profile.directions
                for field in direction.fields
                if field.missing_reason == "skipped" and field.field in SCAN_SKIPPED_NODES
            )

    def restore_progress(self, state: dict, *, interrupted_task_id: str | None = None) -> None:
        self.session = Session(state["catalog_snapshot"], state, retry_invalid_judgments=True)
        self.interrupted_task_id = interrupted_task_id

    @staticmethod
    def _task_id(pending):
        task_id = f"icd10:{pending['node_id']}"
        if "episode_id" in pending:
            task_id += f":episode:{pending['episode_id']}"
        return task_id

    def _record_question(self, result, state):
        if result["status"] != "awaiting_patient":
            return result

        pending = result["pending"]
        question = pending["question"].lower()
        trauma = (pending["tree_id"] == "ptsd"
                  or any(term in question for term in ("创伤", "性侵", "性暴力", "trauma", "sexual violence")))
        if trauma and "avoid_trauma_probing" in state.active_safety_controls:
            return {**result, "status": "manual_review", "reason": "active_trauma_safety_control"}

        task_id = self._task_id(pending)
        source = pending["source"]
        document = result["documents"][source["document_id"]]
        purpose = (
            "核对交接前必需的 ICD-10 条件" if pending["stage"].startswith("handoff_")
            else "补充 ICD-10 节点缺失的患者资料"
        )
        task = next((item for item in state.follow_up_tasks if item.task_id == task_id), None)
        if task is None:
            state.follow_up_tasks.append(follow_up_task({
                "task_id": task_id,
                "field": f"icd10.{pending['node_id']}",
                "node_id": pending["node_id"],
                "purpose": purpose,
                "required_by": [pending["tree_id"]],
                "suggested_question": pending["question"],
                "source_refs": [f"{document['publication_url']} (PDF p.{source['pdf_page']})"],
            }))
        else:
            task.status = "pending"
            task.purpose = purpose
            task.suggested_question = pending["question"]
        state.messages.append({
            "role": "assistant", "message_id": uuid4().hex, "text": pending["question"], "scan_node": "",
        })
        return result

    def start(self):
        if self.session.state["status"] not in {"new", "ready"}:
            raise ValueError("ICD-10 assessment already awaiting a reply or finished")
        state = self.l2.get_session_snapshot(self.session_id)
        if not self.session.state["profile"]["messages"]:
            for message in state.messages:
                if message.get("role") == "patient" and message.get("text", "").strip():
                    self.session.add_message(message["text"], message_id=message["message_id"])
        judge = partial(self.judge, clinical_profile=self.intake)
        result = self._record_question(self.session.advance(judge, defer_unknown=self.deferred_nodes), state)
        if result["status"] == "awaiting_patient":
            self.l2.store.replace(state)
        return result

    def answer(self, patient_text, *, message_id):
        pending = self.session.state["pending"]
        if not pending:
            raise ValueError("No pending ICD-10 question")
        state = self.l2.prepare_follow_up_answer(self.session_id, patient_text, message_id=message_id)
        if state is None:
            return {"status": "l2_rejected"}
        task_id = self._task_id(pending)
        task = next(t for t in state.follow_up_tasks if t.task_id == task_id and t.status == "pending")
        evidence = EvidenceRegistry.add_patient_evidence(
            state, message_id=message_id, quote=patient_text, target_path=f"follow_up_tasks.{task_id}",
        )
        if state.scan_profile is None:
            state.key_narratives.append(ProfileFact(
                value=patient_text, sources=[evidence.evidence_id], patient_quotes=[patient_text],
            ))
        task.answer_evidence_refs.append(evidence.evidence_id)
        task.status = "unresolved"

        # Keep both layers at the original question until the answer passes validation.
        intake = build_clinical_intake(state).model_dump(mode="json")
        judge = partial(self.judge, clinical_profile=intake)
        tree = deepcopy(self.session)
        try:
            result = tree.answer(
                patient_text, judge, message_id=message_id, defer_unknown=self.deferred_nodes,
            )
        except ICD10ModelUnavailable:
            # The answer has passed L1/L2 and is already in the provisional tree.
            self.l2.store.replace(state)
            self.intake = intake
            self.session = tree
            self.interrupted_task_id = task_id
            raise
        result = self._finish_answer(result, state, task)
        self.intake = intake
        self.session = tree
        return result

    def resume_answer(self):
        state = self.l2.get_session_snapshot(self.session_id)
        task = next(item for item in state.follow_up_tasks if item.task_id == self.interrupted_task_id)
        judge = partial(self.judge, clinical_profile=self.intake)
        result = self.session.advance(judge, defer_unknown=self.deferred_nodes)
        result = self._finish_answer(result, state, task)
        self.interrupted_task_id = None
        return result

    def _finish_answer(self, result, state, task):
        next_pending = result.get("pending")
        if not next_pending or self._task_id(next_pending) != task.task_id:
            task.status = "answered"
        result = self._record_question({**result, "patient_evidence_id": task.answer_evidence_refs[-1]}, state)
        self.l2.store.replace(state)
        return result
