from typing import Any

from layers.layer4.schemas.l3_report import ICD10ClinicalReview
from shared.report_integrity import (
    ICD10_OUTPUT_POLICY, ICD10_STANDARD, REQUIRED_L3_CHECKS, l3_report_fingerprint,
)
from .diagnosis.icd10_report import reviewed_diagnosis


MIN_CANDIDATE_CONFIDENCE = 0.5


class L3OutputValidator:
    """L3 对自身诊断输出进行确定性自检，并生成供 L4 验证的凭证。"""

    def validate(self, report: dict[str, Any], *, icd10_result: dict | None = None) -> dict[str, Any]:
        checks: list[dict[str, str]] = []
        diagnosis = report.get("diagnosis") or {}
        primary = diagnosis.get("primary")

        if primary is None:
            for rule_id in sorted(REQUIRED_L3_CHECKS):
                self._check(checks, rule_id, False, "缺少主诊断，无法执行该检查")
            return self._receipt(report, checks)

        candidate_confidence = report.get("candidate_confidence")
        confidence_ok = (
            type(candidate_confidence) in {int, float}
            and MIN_CANDIDATE_CONFIDENCE <= candidate_confidence <= 1
            and candidate_confidence == primary.get("confidence")
            and all(
                type(item.get("confidence")) in {int, float}
                and MIN_CANDIDATE_CONFIDENCE <= item["confidence"] <= 1
                for item in diagnosis.get("secondary", [])
            )
        )
        self._check(
            checks, "V3-CANDIDATE-CONFIDENCE", confidence_ok,
            f"候选诊断支持度={candidate_confidence}，最低门槛={MIN_CANDIDATE_CONFIDENCE}",
        )

        primary_code = primary.get("disorder", "")
        ruled_out_codes = {item.get("disorder", "") for item in diagnosis.get("ruled_out") or []}
        self._check(
            checks,
            "V3-PRIMARY-NOT-RULED-OUT",
            primary_code not in ruled_out_codes,
            f"主诊断={primary.get('disorder', '')}，排除诊断={sorted(ruled_out_codes)}",
        )

        self._check_icd10(report, icd10_result, checks)

        handoff_ok = (
            not report.get("instructions")
            and not any((report.get("recommended_therapy") or {}).values())
            and (report.get("icd10_review") or {}).get("therapy") is None
        )
        self._check(
            checks, "V3-DIAGNOSIS-HANDOFF", handoff_ok,
            "诊断交接只包含诊断、证据及复核结果，治疗计划与指令由 L4 管理",
        )

        return self._receipt(report, checks)

    def _check_icd10(self, report, result, checks):
        review = None
        try:
            review = ICD10ClinicalReview.model_validate(report.get("icd10_review"))
        except ValueError:
            pass
        review_ok = bool(
            report.get("diagnostic_standard") == ICD10_STANDARD
            and review and result and result.get("status") == "completed"
            and result.get("session_id") == review.tree_session_id
            and result.get("catalog_id") == report.get("icd10_catalog_id")
            and report.get("verifier_decision") == "clinician_confirmed"
            and report.get("verifier_routing") == "pass"
            and report.get("verifier_score") is None
            and report.get("severity_level") == review.severity_level
        )
        self._check(checks, "V3-ICD10-CLINICAL-REVIEW", review_ok, "复核必须对应当前已完成的 ICD-10 树及确认结论")

        evidence_ok = False
        detail = "缺少与当前树运行绑定的 ICD-10 复核"
        if review_ok:
            try:
                expected = reviewed_diagnosis(result, review).model_dump(mode="json")
                evidence_ok = expected == report["diagnosis"]
                detail = "与 ICD-10 路径、WHO 出处和原话证据一致" if evidence_ok else "报告诊断或证据与 ICD-10 路径不一致"
            except (KeyError, ValueError) as exc:
                detail = str(exc)
        self._check(checks, "V3-CRITERIA-EVIDENCE", evidence_ok, detail)

    @staticmethod
    def _check(checks, rule_id, passed, detail):
        checks.append({
            "rule_id": rule_id,
            "status": "pass" if passed else "fail",
            "detail": detail,
        })

    @staticmethod
    def _receipt(report, checks):
        passed = all(item["status"] == "pass" for item in checks)
        return {
            "passed": passed,
            "route": "allow_l4" if passed else "reject",
            "checks": checks,
            "payload_hash": l3_report_fingerprint(report),
            "policy_version": ICD10_OUTPUT_POLICY,
        }
