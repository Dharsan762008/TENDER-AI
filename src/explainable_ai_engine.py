import json
from pathlib import Path
from datetime import datetime


BASE_DIR = Path(__file__).resolve().parent.parent

RISK_DIR = BASE_DIR / "data" / "processed" / "risk"
PREDICTIONS_DIR = BASE_DIR / "data" / "processed" / "predictions"
CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "explainable_intelligence"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

TENDER_IDS = [
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005",
]


def load_json(path):
    """Load a JSON report safely."""

    if not path.exists():
        return None

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def explain_risk(risk):
    """Explain why a tender risk was identified."""

    evidence = risk.get("original_evidence", [])

    return {
        "explanation_type": "TENDER_RISK",
        "risk_id": risk.get("risk_id"),
        "category": risk.get("category"),
        "event_type": risk.get("event_type"),
        "identified_status": risk.get("status"),
        "risk_level": risk.get("risk_level"),
        "confidence": risk.get("confidence"),
        "why_identified": risk.get("reason"),
        "supporting_original_evidence": evidence,
        "supporting_revised_evidence": risk.get(
            "revised_evidence", []
        ),
        "recommended_action": risk.get("recommended_action"),
        "automatic_decision": risk.get("automatic_decision"),
        "human_verification_required": (
            risk.get("risk_level") == "REVIEW_REQUIRED"
            or not risk.get("evidence_verified", False)
        ),
    }


def explain_deadline_impact(assessment):
    """Explain why a deadline impact was identified."""

    return {
        "explanation_type": "DEADLINE_IMPACT",
        "field": assessment.get("field"),
        "original_value": assessment.get("original_value"),
        "revised_value": assessment.get("revised_value"),
        "direction": assessment.get("direction"),
        "difference_hours": assessment.get("difference_hours"),
        "impact_level": assessment.get("impact_level"),
        "impact_type": assessment.get("impact_type"),
        "why_identified": assessment.get("reason"),
        "recommended_action": assessment.get("recommended_action"),
        "review_status": assessment.get("review_status"),
        "human_verification_required": (
            assessment.get("review_status")
            != "VERIFIED"
        ),
    }


def explain_unverified_requirement(impact):
    """Explain why a requirement impact remains unverified."""

    return {
        "explanation_type": "UNVERIFIED_REQUIREMENT",
        "category": impact.get("category"),
        "status": impact.get("status"),
        "original_evidence_count": impact.get(
            "original_evidence_count", 0
        ),
        "revised_evidence_count": impact.get(
            "revised_evidence_count", 0
        ),
        "why_identified": impact.get("reason"),
        "interpretation": (
            "No revised counterpart was identified. "
            "This does not establish that the requirement was removed."
        ),
        "human_verification_required": True,
    }


def generate_tender_explanation(tender_id):
    """Generate explanations for one tender."""

    risk_report = load_json(
        RISK_DIR / f"{tender_id}_risk_intelligence.json"
    )

    prediction_report = load_json(
        PREDICTIONS_DIR / f"{tender_id}_change_impact_prediction.json"
    )

    unified_report = load_json(
        CHANGES_DIR / f"{tender_id}_unified_intelligence_report.json"
    )

    missing_sources = []

    if not isinstance(risk_report, dict):
        missing_sources.append("RISK_REPORT")

    if not isinstance(prediction_report, dict):
        missing_sources.append("CHANGE_IMPACT_REPORT")

    if not isinstance(unified_report, dict):
        missing_sources.append("UNIFIED_INTELLIGENCE_REPORT")

    if missing_sources:
        return {
            "tender_id": tender_id,
            "status": "SOURCE_REPORT_MISSING",
            "missing_sources": missing_sources,
            "explanations": [],
        }

    risk_register = risk_report.get("risk_register", [])
    deadline_assessments = prediction_report.get(
        "deadline_assessments", []
    )
    unverified_impacts = prediction_report.get(
        "unverified_requirement_impacts", []
    )

    explanations = []

    for risk in risk_register:
        explanations.append(explain_risk(risk))

    for assessment in deadline_assessments:
        explanations.append(
            explain_deadline_impact(assessment)
        )

    for impact in unverified_impacts:
        explanations.append(
            explain_unverified_requirement(impact)
        )

    return {
        "tender_id": tender_id,
        "status": "EXPLANATIONS_GENERATED",
        "source_reports": [
            "RISK_INTELLIGENCE",
            "CHANGE_IMPACT_PREDICTION",
            "UNIFIED_INTELLIGENCE",
        ],
        "total_explanations": len(explanations),
        "risk_explanations": sum(
            1 for item in explanations
            if item["explanation_type"] == "TENDER_RISK"
        ),
        "deadline_explanations": sum(
            1 for item in explanations
            if item["explanation_type"] == "DEADLINE_IMPACT"
        ),
        "unverified_requirement_explanations": sum(
            1 for item in explanations
            if item["explanation_type"] == "UNVERIFIED_REQUIREMENT"
        ),
        "explanations": explanations,
        "limitations": [
            "Explanations are derived from existing rule-based reports.",
            "Explanations do not independently verify official tender evidence.",
            "Human verification remains necessary for uncertain findings.",
        ],
    }


def main():
    """Generate explainable intelligence reports for all tenders."""

    reports = []

    for tender_id in TENDER_IDS:
        report = generate_tender_explanation(tender_id)
        reports.append(report)

        output_path = (
            OUTPUT_DIR / f"{tender_id}_explainable_report.json"
        )

        output_path.write_text(
            json.dumps(report, indent=4, ensure_ascii=False),
            encoding="utf-8",
        )

        print(
            tender_id,
            "|",
            report["status"],
            "| Explanations:",
            report.get("total_explanations", 0),
        )

    consolidated_report = {
        "report_title": "Explainable Tender Intelligence Report",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "engine_version": "1.0",
        "analysis_type": "RULE_BASED_EXPLANATION",
        "tenders_analyzed": len(reports),
        "tender_reports": reports,
        "limitations": [
            "This engine explains existing assessments; it does not train an ML model.",
            "Source report accuracy depends on the underlying extraction and comparison stages.",
            "Official tender evidence must be manually verified.",
        ],
    }

    consolidated_path = (
        OUTPUT_DIR / "explainable_tender_intelligence_report.json"
    )

    consolidated_path.write_text(
        json.dumps(
            consolidated_report,
            indent=4,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    print("\nExplainable Tender Intelligence completed.")
    print("Tenders analyzed:", len(reports))
    print("Consolidated report:", consolidated_path)


if __name__ == "__main__":
    main()
