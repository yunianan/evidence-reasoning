from collections import defaultdict

from layers.layer2.evidence import EvidenceRegistry
from layers.layer2.scan_assessment import (
    BRANCH_NODES, DIFFERENTIAL_DIRECTIONS, FOLLOWUP_QUESTIONS,
    PROFILE_BRANCH_FIELDS, SCAN_COMMON_FIELDS,
)
from layers.layer2.schemas import L2SessionState
from shared.clinical_profile import (
    ScanProfile, ScanProfileDirection, ScanProfileField, ScanProfileObservation, rejected_scan_directions,
)
from shared.scan_profile_fields import scan_intake_fields


def build_scan_profile(state: L2SessionState, turn: dict) -> ScanProfile:
    evidence_ids = {
        (node.target_path, node.message_id, node.quote): node.evidence_id
        for node in state.evidence_nodes
    }
    findings = defaultdict(list)
    direction_evidence = defaultdict(list)
    outcomes = turn["field_outcomes"]

    def record_evidence(target, message_id, quote):
        key = (f"scan_profile.{target}", message_id, quote)
        if key not in evidence_ids:
            evidence_ids[key] = EvidenceRegistry.add_patient_evidence(
                state, target_path=key[0], message_id=message_id, quote=quote,
            ).evidence_id
        return evidence_ids[key]

    def observation(target, row, status):
        evidence_id = record_evidence(target, row["message_id"], row["quote"])
        context = row.get("context")
        context_id = None
        if context:
            context_id = record_evidence(target, row.get("context_message_id", row["message_id"]), context)
        return ScanProfileObservation(
            evidence_id=evidence_id, state=status, context=context, context_evidence_id=context_id,
        )

    states = {"reported": "present", "denied": "absent", "uncertain": "unknown"}
    for row in turn["findings"]:
        field = row["field"]
        findings[field].append(observation(field, row, states[row["status"]]))
    for row in turn["directions"]:
        branch = row["id"]
        direction_evidence[branch].append(observation(f"directions.{branch}", row, "present"))
        if branch not in BRANCH_NODES[branch] and branch not in findings:
            findings[branch].append(observation(branch, row, "present"))
    if state.scan_profile is not None:
        rejected = rejected_scan_directions(state.flags)
        for direction in state.scan_profile.directions:
            if direction.branch in rejected:
                observations = direction_evidence[direction.branch]
                observations.extend(item for item in direction.evidence if item not in observations)

    def profile_field(field):
        observations = list(dict.fromkeys(
            (item.evidence_id, item.state, item.context, item.context_evidence_id) for item in findings[field]
        ))
        observations = [
            ScanProfileObservation(
                evidence_id=evidence_id, state=status, context=context, context_evidence_id=context_id,
            )
            for evidence_id, status, context, context_id in observations
        ]
        known = [item for item in observations if item.state != "unknown"]
        statuses = {item.state for item in known}
        status, reason = "unknown", None
        if len(statuses) == 2:
            by_status = {stance: {item.context for item in known if item.state == stance} for stance in statuses}
            if by_status["present"] & by_status["absent"]:
                status, reason = "conflict", "conflict"
            else:
                reason = "scope_unclear"
        elif statuses:
            status = next(iter(statuses))
        elif outcomes.get(field) == "skip":
            reason = "skipped"
        else:
            reason = "unclear" if observations or field in outcomes else "not_asked"
        return ScanProfileField(field=field, state=status, observations=observations, missing_reason=reason)

    reported = {key for key in findings if profile_field(key).state == "present"}
    planned = {
        field for branch in direction_evidence for field in scan_intake_fields(
            branch, reported, avoid_trauma="avoid_trauma_probing" in state.active_safety_controls,
        )
    }
    common = list(SCAN_COMMON_FIELDS)
    common.extend(key for key in ("sleep_concern", *FOLLOWUP_QUESTIONS["sleep"])
                  if key in planned or key in findings or key in outcomes)
    directions = []
    for branch, evidence in direction_evidence.items():
        fields = list(dict.fromkeys((branch, *BRANCH_NODES[branch], *PROFILE_BRANCH_FIELDS[branch])))
        if branch == "ocd" and "ocd_sequence" not in findings and "ocd_sequence" not in outcomes:
            fields.remove("ocd_sequence")
        fields.extend(key for key, branches in DIFFERENTIAL_DIRECTIONS.items() if branch in branches)
        if branch == "depression" and "mania_history" in reported:
            fields.extend(FOLLOWUP_QUESTIONS["mania_history"])
        directions.append(ScanProfileDirection(
            branch=branch, evidence=evidence, fields=[profile_field(key) for key in fields],
        ))
    return ScanProfile(common_fields=[profile_field(key) for key in common], directions=directions)
