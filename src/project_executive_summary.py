
import json
import csv
from pathlib import Path
from collections import Counter, defaultdict


BASE_DIR = Path(__file__).resolve().parent.parent
CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"

INPUT_FILE = CHANGES_DIR / "all_tenders_supplier_impact_report.json"
QUALITY_FILE = CHANGES_DIR / "final_report_quality_check.json"

OUTPUT_JSON = CHANGES_DIR / "project_executive_summary.json"
OUTPUT_CSV = CHANGES_DIR / "project_tender_summary.csv"


def load_json(path):
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def count_values(records, field):
    return dict(
        sorted(
            Counter(
                str(record.get(field, "UNKNOWN"))
                for record in records
            ).items()
        )
    )


def build_tender_summary(records):
    tender_groups = defaultdict(list)

    for record in records:
        tender_groups[record.get("tender_id", "UNKNOWN")].append(
            record
        )

    summaries = []

    for tender_id in sorted(tender_groups):
        items = tender_groups[tender_id]

        priorities = Counter(
            item.get("priority", "UNKNOWN")
            for item in items
        )

        statuses = Counter(
            item.get("change_status", "UNKNOWN")
            for item in items
        )

        summaries.append({
            "tender_id": tender_id,
            "recommendation_count": len(items),
            "high_priority": priorities.get("HIGH", 0),
            "medium_priority": priorities.get("MEDIUM", 0),
            "verify_priority": priorities.get("VERIFY", 0),
            "manual_review": priorities.get("MANUAL_REVIEW", 0),
            "not_applicable": priorities.get("NOT_APPLICABLE", 0),
            "postponed_changes": statuses.get("POSTPONED", 0),
            "advanced_changes": statuses.get("ADVANCED", 0),
            "not_mentioned": statuses.get(
                "NOT_MENTIONED_IN_CORRIGENDUM", 0
            )
        })

    return summaries


def build_evidence_summary(records):
    original = Counter()
    revised = Counter()

    for record in records:
        original[
            str(record.get("original_evidence_status", "UNKNOWN"))
        ] += 1

        revised[
            str(record.get("revised_evidence_status", "UNKNOWN"))
        ] += 1

    return {
        "original_evidence_status": dict(sorted(original.items())),
        "revised_evidence_status": dict(sorted(revised.items()))
    }


def build_action_items(records):
    action_items = []

    for record in records:
        priority = record.get("priority", "UNKNOWN")

        if priority in {"HIGH", "VERIFY", "MANUAL_REVIEW"}:
            action_items.append({
                "tender_id": record.get("tender_id"),
                "event_type": record.get("event_type"),
                "change_status": record.get("change_status"),
                "priority": priority,
                "recommended_action": record.get(
                    "recommended_action"
                )
            })

    return action_items


def main():
    print("=" * 65)
    print("PROJECT-LEVEL EXECUTIVE SUMMARY")
    print("=" * 65)

    data = load_json(INPUT_FILE)
    quality = load_json(QUALITY_FILE)

    records = data.get("supplier_recommendations", [])

    if not records:
        raise ValueError(
            "No supplier recommendations found in the input JSON."
        )

    tender_summary = build_tender_summary(records)

    priority_summary = count_values(records, "priority")
    change_summary = count_values(records, "change_status")

    evidence_summary = build_evidence_summary(records)

    action_items = build_action_items(records)

    total_tenders = len({
        record.get("tender_id") for record in records
    })

    executive_summary = {
        "project_name": "TENDER AI",
        "report_title": "Project-Level Executive Summary",
        "overall_statistics": {
            "tenders_processed": total_tenders,
            "total_recommendations": len(records),
            "high_priority": priority_summary.get("HIGH", 0),
            "verify_required": priority_summary.get("VERIFY", 0),
            "manual_review_required": priority_summary.get(
                "MANUAL_REVIEW", 0
            ),
            "postponed_changes": change_summary.get("POSTPONED", 0),
            "advanced_changes": change_summary.get("ADVANCED", 0),
            "not_mentioned_in_corrigendum": change_summary.get(
                "NOT_MENTIONED_IN_CORRIGENDUM", 0
            )
        },
        "priority_distribution": priority_summary,
        "change_status_distribution": change_summary,
        "evidence_verification_summary": evidence_summary,
        "tender_wise_summary": tender_summary,
        "action_items_requiring_attention": action_items,
        "quality_validation": {
            "status": quality.get("status", "UNKNOWN"),
            "issue_count": quality.get("issue_count", "UNKNOWN"),
            "json_csv_match": quality.get("json_csv_match", False)
        },
        "interpretation_note": (
            "Recommendations are preliminary rule-based outputs. "
            "VERIFY and MANUAL_REVIEW items require human checking. "
            "NOT_MENTIONED_IN_CORRIGENDUM does not mean unchanged "
            "or deleted. Evidence validation checks extracted text "
            "and page references, not legal correctness."
        )
    }

    with open(
        OUTPUT_JSON,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            executive_summary,
            file,
            indent=4,
            ensure_ascii=False
        )

    csv_fields = [
        "tender_id",
        "recommendation_count",
        "high_priority",
        "medium_priority",
        "verify_priority",
        "manual_review",
        "not_applicable",
        "postponed_changes",
        "advanced_changes",
        "not_mentioned"
    ]

    with open(
        OUTPUT_CSV,
        "w",
        encoding="utf-8-sig",
        newline=""
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=csv_fields
        )

        writer.writeheader()
        writer.writerows(tender_summary)

    print("\nOVERALL STATISTICS")
    print("-" * 65)

    for key, value in executive_summary[
        "overall_statistics"
    ].items():
        print(f"{key.replace('_', ' ').title()}: {value}")

    print("\nPRIORITY DISTRIBUTION")
    for key, value in priority_summary.items():
        print(f"{key}: {value}")

    print("\nCHANGE STATUS DISTRIBUTION")
    for key, value in change_summary.items():
        print(f"{key}: {value}")

    print("\nTENDER-WISE SUMMARY")
    for tender in tender_summary:
        print(
            f"{tender['tender_id']} | "
            f"Recommendations: {tender['recommendation_count']} | "
            f"HIGH: {tender['high_priority']} | "
            f"VERIFY: {tender['verify_priority']} | "
            f"MANUAL REVIEW: {tender['manual_review']}"
        )

    print("\nQUALITY VALIDATION")
    print("Status:", quality.get("status", "UNKNOWN"))
    print("Issues:", quality.get("issue_count", "UNKNOWN"))

    print("\nFILES GENERATED")
    print("JSON:", OUTPUT_JSON.name)
    print("CSV:", OUTPUT_CSV.name)

    print("\nExecutive summary generation completed.")


if __name__ == "__main__":
    main()
