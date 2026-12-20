
import json
from pathlib import Path
from datetime import datetime


BASE_DIR = Path(__file__).resolve().parent.parent

CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "risk"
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


def classify_risk(category, status, evidence_verified=False):
    """Assign an explainable risk classification."""

    if status in {
        "NOT_MENTIONED_IN_CORRIGENDUM",
        "NOT_FOUND_IN_CORRIGENDUM_TEXT",
        "REQUIRES_MANUAL_REVIEW",
    }:
        return {
            "risk_level": "REVIEW_REQUIRED",
            "confidence": "LOW",
            "reason": "No confirmed revised counterpart was identified. Manual verification is required.",
        }

    if status in {"MODIFIED", "POSTPONED", "ADVANCED", "DIFFERENT"}:
        return {
            "risk_level": "MEDIUM",
            "confidence": "MEDIUM" if evidence_verified else "LOW",
            "reason": (
                "A change was detected, but source evidence has not been independently verified."
                if not evidence_verified
                else "A change was detected and its evidence is marked verified."
            ),
        }

    if status in {"SAME_VALUE", "UNCHANGED"}:
        return {
            "risk_level": "LOW",
            "confidence": "LOW" if not evidence_verified else "MEDIUM",
            "reason": (
                "The values appear unchanged; source verification is still required."
                if not evidence_verified
                else "The values are marked verified as unchanged."
            ),
        }

    return {
        "risk_level": "REVIEW_REQUIRED",
        "confidence": "LOW",
        "reason": "The available data does not support a reliable risk classification.",
    }


def build_field_risks(tender_id, field_records):
    """Convert field comparison records into risk records."""

    risks = []

    for record in field_records:
                # Pre-bid changes are already covered by the unified deadline report.
        if record.get("field") == "PRE_BID_DATE":
            continue
        if record.get("tender_id") != tender_id:
            continue

        status = record.get("change_status", "UNKNOWN")
        verified = record.get("evidence_verified", False)

        classification = classify_risk(
            record.get("category", "UNKNOWN"),
            status,
            verified,
        )

        risks.append({
            "risk_id": f"{tender_id}_{record.get('field', 'UNKNOWN')}",
            "category": record.get("category", "UNKNOWN"),
            "field": record.get("field", "UNKNOWN"),
            "status": status,
            "original_value": record.get("original_value"),
            "revised_value": record.get("revised_value"),
            "original_page": record.get("original_page"),
            "revised_page": record.get("revised_page"),
            "evidence_verified": verified,
            **classification,
            "automatic_decision": "NOT_FINALIZED",
        })

    return risks


def build_deadline_risks(unified_report):
    """Identify deadline risks from unified intelligence data."""

    risks = []

    for event in unified_report.get("date_changes", []):
        status = event.get("status", "UNKNOWN")

        classification = classify_risk(
            "DEADLINE",
            status,
            False,
        )

        if (
            status == "NOT_APPLICABLE"
            or event.get("priority") == "NOT_APPLICABLE"
        ):
            continue

        risks.append({
            "risk_id": f"{unified_report.get('tender_id')}_{event.get('event_type')}",
            "category": "DEADLINE",
            "event_type": event.get("event_type"),
            "status": status,
            "original_date": event.get("original_date"),
            "revised_date": event.get("revised_date"),
            "original_evidence": event.get("original_evidence", []),
            "revised_evidence": event.get("revised_evidence", []),
            "recommended_action": event.get("recommended_action"),
            "evidence_verified": False,
            **classification,
            "automatic_decision": "NOT_FINALIZED",
        })

    return risks

def build_requirement_risks(tender_id, requirement_data):
    """Flag requirement categories that need manual review."""

    risks = []

    for item in requirement_data.get("categories", []):
        category = item.get("category", "UNKNOWN")
        status = item.get("status", "UNKNOWN")

        original_count = len(item.get("original_evidence", []))
        revised_count = len(item.get("revised_evidence", []))

        if revised_count == 0 and original_count > 0:
            risk_status = "NOT_FOUND_IN_CORRIGENDUM_TEXT"
        else:
            risk_status = status

        classification = classify_risk(
            category,
            risk_status,
            False,
        )

        risks.append({
            "risk_id": f"{tender_id}_{category}_REQUIREMENT",
            "category": category,
            "status": risk_status,
            "original_evidence_count": original_count,
            "revised_evidence_count": revised_count,
            "evidence_verified": False,
            **classification,
            "recommended_action": (
                "Compare the original tender requirement with the latest "
                "official corrigendum and verify manually."
            ),
            "automatic_decision": "NOT_FINALIZED",
        })

    return risks

def generate_tender_risk_report(tender_id, field_records):
    """Generate a consolidated, explainable tender risk report."""

    unified_path = CHANGES_DIR / f"{tender_id}_unified_intelligence_report.json"
    requirement_path = CHANGES_DIR / f"{tender_id}_requirement_candidates.json"

    unified_data = load_json(unified_path)
    requirement_data = load_json(requirement_path)

    risks = []

    if unified_data:
        risks.extend(build_deadline_risks(unified_data))

    risks.extend(build_field_risks(tender_id, field_records))

    if requirement_data:
        risks.extend(build_requirement_risks(tender_id, requirement_data))

    review_count = sum(
        1 for risk in risks
        if risk["risk_level"] == "REVIEW_REQUIRED"
    )

    medium_count = sum(
        1 for risk in risks
        if risk["risk_level"] == "MEDIUM"
    )

    low_count = sum(
        1 for risk in risks
        if risk["risk_level"] == "LOW"
    )

    report = {
        "tender_id": tender_id,
        "report_title": "Tender Risk Intelligence Report",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "engine_version": "1.0",
        "total_risks_identified": len(risks),
        "risk_summary": {
            "review_required": review_count,
            "medium": medium_count,
            "low": low_count,
        },
        "risk_register": risks,
        "overall_status": (
            "MANUAL_REVIEW_REQUIRED"
            if review_count > 0
            else "RISK_ASSESSMENT_GENERATED"
        ),
        "limitations": [
            "Risk classifications are rule-based, not trained predictions.",
            "Keyword absence does not prove a requirement was removed.",
            "Detected changes require official source verification.",
            "The report does not make legal or procurement eligibility decisions.",
        ],
    }

    output_path = OUTPUT_DIR / f"{tender_id}_risk_intelligence.json"

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(report, file, indent=4, ensure_ascii=False)

    return report


def main():
    field_path = CHANGES_DIR / "field_value_comparison.json"
    field_records = load_json(field_path)

    if not isinstance(field_records, list):
        raise ValueError("Field comparison data is missing or has an invalid format.")

    for tender_id in TENDER_IDS:
        report = generate_tender_risk_report(tender_id, field_records)

        print(
            f"{tender_id} | "
            f"Risks: {report['total_risks_identified']} | "
            f"Review required: {report['risk_summary']['review_required']} | "
            f"Medium: {report['risk_summary']['medium']} | "
            f"Low: {report['risk_summary']['low']}"
        )

    print("\nTender Risk Intelligence Engine completed.")
    print(f"Reports saved in: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
