from __future__ import annotations

from typing import Any

from layers.layer2.schemas import ClinicalIntake
from shared.clinical_profile import scan_handoff_directions
from shared.l2_l3_contract import L2_L3_REQUIRED_DIAGNOSTIC_FIELDS, requirement_value


# 仅用于校验已保存画像中的逐题分值。
SAVED_SCALE_MAXIMA = {
    "PHQ-9": (3,) * 9,
    "GAD-7": (3,) * 7,
    "PCL-5": (4,) * 20,
    "Y-BOCS": (4,) * 10,
    "ISI": (4,) * 7,
    "MDQ": (1,) * 14 + (3,),
}


class L2ExitGuardError(ValueError):
    pass


class L2ExitGuard:
    """L2→L3 硬守卫；不判断诊断，只验证画像质量和证据完整性。"""

    def verify(self, intake: ClinicalIntake) -> dict[str, Any]:
        violations: list[str] = []
        evidence_by_id = {
            node.evidence_id: node for node in intake.evidence_nodes
        }
        evidence_ids = set(evidence_by_id)

        if intake.information_sufficiency != "sufficient":
            violations.append("患者画像信息不足")
        if intake.scan_profile is not None:
            self._verify_scan_profile(intake, evidence_by_id, violations)
        else:
            if intake.patient_confirmation != "confirmed":
                violations.append("患者尚未确认画像")
            if intake.missing_dimensions:
                violations.append("仍有未完成的信息维度")
            for requirement in L2_L3_REQUIRED_DIAGNOSTIC_FIELDS:
                value = requirement_value(intake.diagnostic_context, requirement.field)
                if value is None:
                    violations.append(f"缺少L3必需字段：{requirement.missing_label}")
                    continue
                sources = intake.diagnostic_context.sources.get(requirement.field, [])
                if not sources and not (requirement.field == "symptom_duration_days" and intake.diagnostic_context.duration_evidence):
                    violations.append(f"L3必需字段 {requirement.field} 缺少证据")

        for duration in intake.diagnostic_context.duration_evidence:
            if not duration.evidence_refs or any(ref not in evidence_by_id or duration.raw_span not in evidence_by_id[ref].quote
                                                 for ref in duration.evidence_refs):
                violations.append("病程区间缺少匹配的患者原文证据")
        for fact in intake.clinical_facts:
            if not fact.evidence_refs or any(ref not in evidence_by_id or fact.raw_span not in evidence_by_id[ref].quote
                                             for ref in fact.evidence_refs):
                violations.append("症状属性缺少匹配的患者原文证据")

        for symptom in intake.key_symptoms_extracted:
            if not set(symptom.sources).issubset(evidence_ids):
                violations.append(f"症状 {symptom.symptom} 的证据节点不存在")
            if not symptom.patient_quotes:
                violations.append(f"症状 {symptom.symptom} 缺少患者原话")
            for source in symptom.sources:
                node = evidence_by_id.get(source)
                if node is None:
                    continue
                if node.target_path != f"symptoms.{symptom.symptom}":
                    violations.append(
                        f"症状 {symptom.symptom} 的证据指向其他画像字段"
                    )
                if node.quote not in symptom.patient_quotes:
                    violations.append(
                        f"症状 {symptom.symptom} 的证据原话与画像不一致"
                    )

        fact_groups = (
            ("emotions", intake.emotions),
            ("cognitive_patterns", intake.cognitive_patterns),
            ("patient_goals", intake.patient_goal_facts),
            ("key_narratives", intake.key_narratives),
            ("functional_impairments", intake.functional_impairments),
            ("focus_topics", intake.focus_topic_facts),
            ("change_talk", intake.change_talk),
            ("sustain_talk", intake.sustain_talk),
        )
        for prefix, facts in fact_groups:
            for index, fact in enumerate(facts):
                if not set(fact.sources).issubset(evidence_ids):
                    violations.append(f"{prefix} 字段引用了不存在的证据")
                for source in fact.sources:
                    node = evidence_by_id.get(source)
                    if node is None:
                        continue
                    if node.target_path != f"{prefix}.{index}":
                        violations.append(f"{prefix} 的证据指向其他画像字段")
                    if node.quote not in fact.patient_quotes:
                        violations.append(f"{prefix} 的证据原话与画像不一致")

        for name, result in intake.scale_results.items():
            if result.status != "completed":
                continue
            maxima = SAVED_SCALE_MAXIMA.get(name)
            if maxima is None:
                violations.append(f"未知量表：{name}")
                continue
            expected_items = set(range(1, len(maxima) + 1))
            if set(result.items) != expected_items:
                violations.append(f"{name} 量表题目不完整")
                continue
            for number, score in result.items.items():
                if not 0 <= score <= maxima[number - 1]:
                    violations.append(f"{name} 第{number}题分值越界")
            expected_score = sum(result.items[number] for number in (range(1, 14) if name == "MDQ" else expected_items))
            if result.score != expected_score:
                violations.append(f"{name} 总分与逐题分值不一致")
            if not set(result.evidence_ids).issubset(evidence_ids):
                violations.append(f"{name} 引用了不存在的证据节点")
            expected_targets = {
                f"scale_results.{name}.items.{number}" for number in result.items
            }
            actual_targets = {
                evidence_by_id[source].target_path
                for source in result.evidence_ids
                if source in evidence_by_id
            }
            if expected_targets != actual_targets:
                violations.append(f"{name} 逐题证据与题号不一致")

        context_values = {
            "symptom_duration_days": intake.diagnostic_context.symptom_duration_days,
            "functional_impairment": intake.diagnostic_context.functional_impairment,
            "mania_or_hypomania_history": intake.diagnostic_context.mania_or_hypomania_history,
            "substance_or_medical_cause": intake.diagnostic_context.substance_or_medical_cause,
            "differential_diagnoses_assessed": intake.diagnostic_context.differential_diagnoses_assessed,
            "evidence_conflicts": intake.diagnostic_context.evidence_conflicts,
            "relapse_count": intake.diagnostic_context.relapse_count,
            "rhythm_disturbance": intake.diagnostic_context.rhythm_disturbance,
            "exposure_avoidant": intake.diagnostic_context.exposure_avoidant,
            "ritual_behaviors": intake.diagnostic_context.ritual_behaviors,
            "insomnia_chief_complaint": intake.diagnostic_context.insomnia_chief_complaint,
            "chronic_months": intake.diagnostic_context.chronic_months,
            "interpersonal_conflicts": intake.diagnostic_context.interpersonal_conflicts,
            "interpersonal_impairment": intake.diagnostic_context.interpersonal_impairment,
            "single_focus": intake.diagnostic_context.single_focus,
            "psychotic_symptoms": intake.diagnostic_context.psychotic_symptoms,
            "substance_active": intake.diagnostic_context.substance_active,
            "severe_dissociation": intake.diagnostic_context.severe_dissociation,
        }
        for field, value in context_values.items():
            if value is None:
                continue
            sources = intake.diagnostic_context.sources.get(field, [])
            if not sources:
                violations.append(f"结构化字段 {field} 缺少证据")
            for source in sources:
                node = evidence_by_id.get(source)
                if node is None:
                    violations.append(f"结构化字段 {field} 引用了不存在的证据")
                elif node.target_path != f"diagnostic_context.{field}":
                    violations.append(f"结构化字段 {field} 的证据指向错误")

        motivation_values = (
            intake.motivation.importance,
            intake.motivation.confidence,
            intake.motivation.readiness,
        )
        if any(value is not None for value in motivation_values):
            if not intake.motivation.sources:
                violations.append("改变动机评分缺少证据")
            elif not set(intake.motivation.sources).issubset(evidence_ids):
                violations.append("改变动机评分引用了不存在的证据")

        conflicts = intake.diagnostic_context.evidence_conflicts or []
        if intake.scan_profile is None and any(item.get("resolved") is not True for item in conflicts):
            violations.append("存在未解决的证据冲突")

        return {
            "status": "pass" if not violations else "fail",
            "route": "allow_l3" if not violations else "return_to_l2",
            "violations": violations,
            "evidence_node_count": len(evidence_ids),
        }

    @staticmethod
    def _verify_scan_profile(intake, evidence_by_id, violations):
        profile = intake.scan_profile
        if not scan_handoff_directions(profile, intake.flags) or intake.patient_confirmation == "paused":
            violations.append("缺少画像已完成的访谈方向，或患者已暂停")
        if len({direction.branch for direction in profile.directions}) != len(profile.directions):
            violations.append("SCAN 画像含重复方向")
        fields = list(profile.common_fields)
        scoped_evidence = []
        for direction in profile.directions:
            fields.extend(direction.fields)
            scoped_evidence.extend((f"directions.{direction.branch}", row) for row in direction.evidence)
        for field in fields:
            scoped_evidence.extend((field.field, row) for row in field.observations)
        for target, observation in scoped_evidence:
            node = evidence_by_id.get(observation.evidence_id)
            if (node is None or node.target_path != f"scan_profile.{target}"
                    or node.source_type != "patient_message" or not node.quote.strip()):
                violations.append(f"SCAN 画像字段 {target} 缺少匹配的患者证据")
            if observation.context:
                context_node = evidence_by_id.get(observation.context_evidence_id)
                if (context_node is None or context_node.target_path != f"scan_profile.{target}"
                        or context_node.source_type != "patient_message" or context_node.quote != observation.context):
                    violations.append(f"SCAN 画像字段 {target} 缺少匹配的时间或情境证据")

    def assert_valid(self, intake: ClinicalIntake) -> dict[str, Any]:
        result = self.verify(intake)
        if result["status"] != "pass":
            raise L2ExitGuardError("；".join(result["violations"]))
        return result
