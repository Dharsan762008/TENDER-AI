
import json
from pathlib import Path
from datetime import datetime


BASE_DIR = Path(__file__).resolve().parent.parent

CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"
RISK_DIR = BASE_DIR / "data" / "processed" / "risk"

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "predictions"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

TENDER_IDS = [
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005",
]


def load_json(file_path):
    """Load JSON safely."""

    if not file_path.exists():
        return None

    try:
        with open(file_path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return None


def assess_deadline_impact(record):
    """Assess the operational impact of a detected deadline change."""

    direction = record.get("direction", "UNKNOWN")
    difference_hours = record.get("difference_hours")
    additional_review = record.get(
        "additional_date_review_required", False
    )

    if additional_review:
        return {
            "impact_level": "REVIEW_REQUIRED",
            "impact_type": "DATE_AMBIGUITY",
            "reason": (
                "Additional date review is required before "
                "the deadline impact can be finalized."
            ),
            "recommended_action": (
                "Inspect the original and revised date evidence "
                "and verify the official tender schedule."
            ),
        }

    if direction == "ADVANCED":
        return {
            "impact_level": "HIGH",
            "impact_type": "REDUCED_PREPARATION_TIME",
            "reason": (
                f"The pre-bid deadline moved earlier by "
                f"{abs(difference_hours)} hours."
            ),
            "recommended_action": (
                "Review the revised schedule immediately and "
                "complete pending pre-bid preparation."
            ),
        }

    if direction == "POSTPONED":
        return {
            "impact_level": "MEDIUM",
            "impact_type": "EXTENDED_PREPARATION_TIME",
            "reason": (
                f"The pre-bid deadline moved later by "
                f"{difference_hours} hours."
            ),
            "recommended_action": (
                "Update the preparation calendar and verify "
                "the revised official schedule."
            ),
        }

    return {
        "impact_level": "REVIEW_REQUIRED",
        "impact_type": "UNKNOWN_DIRECTION",
        "reason": "The available date direction is not recognized.",
        "recommended_action": (
            "Manually inspect the original and revised date values."
        ),
    }


def build_tender_prediction(tender_id, date_records, risk_report):
    """Build an explainable tender change impact assessment."""

    matching_records = [
        record
        for record in date_records
        if record.get("tender_id") == tender_id
    ]

    deadline_assessments = []

    for record in matching_records:
        assessment = assess_deadline_impact(record)

        deadline_assessments.append({
            "field": record.get("field"),
            "original_value": record.get("original_value"),
            "revised_value": record.get("revised_value"),
            "direction": record.get("direction"),
            "difference_hours": record.get("difference_hours"),
            "review_status": record.get("review_status"),
            **assessment,
        })

    unverified_categories = []

    if risk_report:
        for risk in risk_report.get("risk_register", []):
            if risk.get("status") == "NOT_FOUND_IN_CORRIGENDUM_TEXT":
                unverified_categories.append({
                    "category": risk.get("category"),
                    "status": "UNVERIFIED_REQUIREMENT_IMPACT",
                    "original_evidence_count": risk.get(
                        "original_evidence_count", 0
                    ),
                    "revised_evidence_count": risk.get(
                        "revised_evidence_count", 0
                    ),
                    "reason": (
                        "No revised counterpart was identified. "
                        "This does not prove the requirement was removed."
                    ),
                })

    review_count = sum(
        1 for item in deadline_assessments
        if item["impact_level"] == "REVIEW_REQUIRED"
    )

    high_count = sum(
        1 for item in deadline_assessments
        if item["impact_level"] == "HIGH"
    )

    medium_count = sum(
        1 for item in deadline_assessments
        if item["impact_level"] == "MEDIUM"
    )

    return {
        "tender_id": tender_id,
        "report_title": "Tender Change Impact Assessment",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "engine_version": "1.0",
        "assessment_type": "RULE_BASED_EXPLAINABLE_ASSESSMENT",
        "deadline_assessments": deadline_assessments,
        "unverified_requirement_impacts": unverified_categories,
        "impact_summary": {
            "high": high_count,
            "medium": medium_count,
            "review_required": review_count,
            "unverified_requirement_categories": len(
                unverified_categories
            ),
        },
        "overall_status": (
            "MANUAL_REVIEW_REQUIRED"
            if review_count > 0 or unverified_categories
            else "ASSESSMENT_GENERATED"
        ),
        "limitations": [
            "This is a rule-based impact assessment, not a trained ML prediction.",
            "Deadline direction does not establish official schedule validity.",
            "Missing revised requirements do not prove removal.",
            "Official tender sources must be verified before decisions.",
        ],
    }


def main():
    date_path = CHANGES_DIR / "change_direction_analysis.json"

    date_records = load_json(date_path)

    if not isinstance(date_records, list):
        raise ValueError("Date comparison data is missing or invalid.")

    for tender_id in TENDER_IDS:
        risk_path = RISK_DIR / f"{tender_id}_risk_intelligence.json"
        risk_report = load_json(risk_path)

        prediction = build_tender_prediction(
            tender_id,
            date_records,
            risk_report,
        )

        output_path = OUTPUT_DIR / (
            f"{tender_id}_change_impact_prediction.json"
        )

        with open(output_path, "w", encoding="utf-8") as file:
            json.dump(
                prediction,
                file,
                indent=4,
                ensure_ascii=False,
            )

        print(
            f"{tender_id} | "
            f"Impact: {prediction['impact_summary']} | "
            f"Status: {prediction['overall_status']}"
        )

    print("\nTender Change Impact Assessment completed.")
    print(f"Reports saved in: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
