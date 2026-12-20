
import json
from pathlib import Path
from datetime import datetime
from collections import Counter


BASE_DIR = Path(__file__).resolve().parent.parent

CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"
RISK_DIR = BASE_DIR / "data" / "processed" / "risk"
PREDICTIONS_DIR = BASE_DIR / "data" / "processed" / "predictions"

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "predictive_intelligence"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


TENDER_IDS = [
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005",
]


def load_json(path):
    """Load JSON data safely."""

    if not path.exists():
        return None

    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return None


def analyze_change_patterns(ai_reports):
    """Analyze historical tender change patterns."""

    directions = Counter()
    changed_fields = Counter()
    impact_levels = Counter()
    verification_count = 0

    for record in ai_reports:
        direction = record.get(
            "change_direction", {}
        ).get("direction", "UNKNOWN")

        field = record.get(
            "change_detection", {}
        ).get("field", "UNKNOWN")

        impact = record.get(
            "supplier_impact", {}
        ).get("impact_level", "UNKNOWN")

        directions[direction] += 1
        changed_fields[field] += 1
        impact_levels[impact] += 1

        if record.get(
            "semantic_matching", {}
        ).get("manual_verification_required", False):
            verification_count += 1

    return {
        "tenders_analyzed": len(ai_reports),
        "direction_distribution": dict(directions),
        "changed_field_distribution": dict(changed_fields),
        "supplier_impact_distribution": dict(impact_levels),
        "manual_verification_count": verification_count,
        "observed_patterns": [
            {
                "pattern": direction,
                "count": count,
                "observed_share_percent": round(
                    count / len(ai_reports) * 100, 2
                ) if ai_reports else 0,
            }
            for direction, count in directions.items()
        ],
    }


def analyze_supplier_patterns(supplier_report):
    """Analyze consolidated supplier recommendation patterns."""

    recommendations = supplier_report.get(
        "supplier_recommendations", []
    )

    priorities = Counter()
    statuses = Counter()
    event_types = Counter()

    for record in recommendations:
        priorities[record.get("priority", "UNKNOWN")] += 1
        statuses[record.get("change_status", "UNKNOWN")] += 1
        event_types[record.get("event_type", "UNKNOWN")] += 1

    return {
        "total_recommendations": len(recommendations),
        "priority_distribution": dict(priorities),
        "change_status_distribution": dict(statuses),
        "event_type_distribution": dict(event_types),
        "unverified_recommendations": sum(
            1 for record in recommendations
            if record.get("priority") in ["VERIFY", "MANUAL_REVIEW"]
        ),
    }


def analyze_tender_indicators(tender_id):
    """Build intelligence indicators for an individual tender."""

    risk_report = load_json(
        RISK_DIR / f"{tender_id}_risk_intelligence.json"
    )

    prediction_report = load_json(
        PREDICTIONS_DIR /
        f"{tender_id}_change_impact_prediction.json"
    )

    if not risk_report or not prediction_report:
        return {
            "tender_id": tender_id,
            "status": "SOURCE_REPORT_MISSING",
            "indicators": [],
        }

    indicators = []

    risk_summary = risk_report.get("risk_summary", {})
    impact_summary = prediction_report.get("impact_summary", {})

    if risk_report.get("overall_status") == "MANUAL_REVIEW_REQUIRED":
        indicators.append({
            "indicator": "TENDER_RISK_REQUIRES_REVIEW",
            "severity": "REVIEW",
            "explanation": (
                "The tender risk assessment requires manual verification."
            ),
        })

    if impact_summary.get("high", 0) > 0:
        indicators.append({
            "indicator": "HIGH_DEADLINE_IMPACT",
            "severity": "HIGH",
            "explanation": (
                "The detected deadline change may reduce supplier "
                "preparation time."
            ),
        })

    if impact_summary.get("review_required", 0) > 0:
        indicators.append({
            "indicator": "DATE_REVIEW_REQUIRED",
            "severity": "REVIEW",
            "explanation": (
                "Additional date verification is required."
            ),
        })

    unverified_count = impact_summary.get(
        "unverified_requirement_categories", 0
    )

    if unverified_count > 0:
        indicators.append({
            "indicator": "UNVERIFIED_REQUIREMENT_IMPACT",
            "severity": "REVIEW",
            "count": unverified_count,
            "explanation": (
                "Some original requirements have no identified "
                "revised counterparts. Their removal is not established."
            ),
        })

    return {
        "tender_id": tender_id,
        "status": prediction_report.get(
            "overall_status", "UNKNOWN"
        ),
        "risk_summary": risk_summary,
        "impact_summary": impact_summary,
        "indicators": indicators,
    }


def generate_recommendations(change_patterns, supplier_patterns):
    """Generate recommendations from observed patterns."""

    recommendations = []

    if change_patterns.get("manual_verification_count", 0) > 0:
        recommendations.append({
            "priority": "HIGH",
            "recommendation": (
                "Verify semantic clause matches against original "
                "and revised tender documents."
            ),
            "reason": (
                "Manual verification was required in the analyzed records."
            ),
        })

    if change_patterns.get(
        "direction_distribution", {}
    ).get("ADVANCED", 0) > 0:
        recommendations.append({
            "priority": "HIGH",
            "recommendation": (
                "Check revised deadlines promptly when a date is advanced."
            ),
            "reason": (
                "An advanced pre-bid date was observed in the dataset."
            ),
        })

    if supplier_patterns.get("unverified_recommendations", 0) > 0:
        recommendations.append({
            "priority": "HIGH",
            "recommendation": (
                "Verify tender events that are not mentioned in the "
                "available corrigendum."
            ),
            "reason": (
                "Some event changes require confirmation from the "
                "official tender source."
            ),
        })

    return recommendations


def main():
    """Generate the consolidated predictive intelligence report."""

    ai_reports = load_json(
        CHANGES_DIR / "ai_intelligence_report.json"
    )

    supplier_report = load_json(
        CHANGES_DIR / "all_tenders_supplier_impact_report.json"
    )

    if not isinstance(ai_reports, list):
        raise ValueError("AI intelligence report is missing or invalid.")

    if not isinstance(supplier_report, dict):
        raise ValueError("Supplier impact report is missing or invalid.")

    change_patterns = analyze_change_patterns(ai_reports)

    supplier_patterns = analyze_supplier_patterns(
        supplier_report
    )

    tender_indicators = [
        analyze_tender_indicators(tender_id)
        for tender_id in TENDER_IDS
    ]

    recommendations = generate_recommendations(
        change_patterns,
        supplier_patterns,
    )

    report = {
        "report_title": "Predictive Tender Intelligence Report",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "engine_version": "1.0",
        "analysis_type": "HISTORICAL_PATTERN_BASED_INTELLIGENCE",
        "dataset_scope": {
            "tenders_analyzed": len(ai_reports),
            "tender_ids": [
                record.get("tender_id")
                for record in ai_reports
            ],
        },
        "historical_change_patterns": change_patterns,
        "supplier_impact_patterns": supplier_patterns,
        "tender_intelligence_indicators": tender_indicators,
        "intelligence_recommendations": recommendations,
        "limitations": [
            "Analysis is based on only five tender records.",
            "Observed shares describe this dataset, not the wider tender market.",
            "This engine does not use a trained machine learning model.",
            "Historical patterns do not establish future outcomes.",
            "Official tender evidence must be manually verified.",
        ],
    }

    output_path = (
        OUTPUT_DIR / "predictive_tender_intelligence_report.json"
    )

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(
            report,
            file,
            indent=4,
            ensure_ascii=False,
        )

    print("Predictive Tender Intelligence completed.")
    print("Tenders analyzed:", len(ai_reports))
    print("Supplier recommendations:", supplier_patterns[
        "total_recommendations"
    ])
    print("Tender indicators:", len(tender_indicators))
    print("Recommendations:", len(recommendations))
    print("Report saved:", output_path)


if __name__ == "__main__":
    main()
