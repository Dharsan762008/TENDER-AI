
import json
import csv
from pathlib import Path
from collections import Counter


BASE_DIR = Path(__file__).resolve().parent.parent
CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"

TENDER_IDS = [
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005"
]


def load_json(path):
    if not path.exists():
        print(f"WARNING: Missing file: {path.name}")
        return None

    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        print(f"ERROR reading {path.name}: {error}")
        return None


def extract_records(data, required_keys):
    records = []

    def search(value):
        if isinstance(value, dict):

            if all(key in value for key in required_keys):
                records.append(value)
                return

            for child in value.values():
                if isinstance(child, (dict, list)):
                    search(child)

        elif isinstance(value, list):
            for item in value:
                search(item)

    search(data)
    return records


def get_evidence_status(verification_data, event_type, side):
    if not isinstance(verification_data, dict):
        return "NOT_AVAILABLE"

    records = verification_data.get(
        "verification_records", []
    )

    matching_statuses = [
        record.get("status")
        for record in records
        if record.get("event_type") == event_type
        and record.get("side") == side
    ]

    if not matching_statuses:
        return "NOT_AVAILABLE"

    if "VERIFIED" in matching_statuses:
        return "VERIFIED"

    if "NOT_APPLICABLE" in matching_statuses:
        return "NOT_APPLICABLE"

    return ", ".join(matching_statuses)


def consolidate_tender(tender_id):
    action_file = (
        CHANGES_DIR /
        f"{tender_id}_supplier_actions.json"
    )

    unified_file = (
        CHANGES_DIR /
        f"{tender_id}_unified_intelligence_report.json"
    )

    verification_file = (
        CHANGES_DIR /
        f"{tender_id}_evidence_verification.json"
    )

    action_data = load_json(action_file)
    unified_data = load_json(unified_file)
    verification_data = load_json(verification_file)

    if action_data is None or unified_data is None:
        print(f"ERROR: Required report missing for {tender_id}")
        return None

    action_records = extract_records(
        action_data,
        {"event_type", "recommended_action"}
    )

    date_records = unified_data.get("date_changes", [])

    date_lookup = {
        item.get("event_type"): item
        for item in date_records
        if item.get("event_type")
    }

    consolidated = []

    for action in action_records:
        event_type = action.get("event_type")
        date_record = date_lookup.get(event_type, {})

        original_evidence_status = get_evidence_status(
            verification_data,
            event_type,
            "ORIGINAL"
        )

        revised_evidence_status = get_evidence_status(
            verification_data,
            event_type,
            "REVISED"
        )

        priority = action.get("priority", "UNCLASSIFIED")

        item = {
            "tender_id": tender_id,
            "event_type": event_type,

            "change_status": action.get(
                "status",
                date_record.get("status", "UNKNOWN")
            ),

            "original_date": action.get(
                "original_date",
                date_record.get("original_date")
            ),

            "revised_date": action.get(
                "revised_date",
                date_record.get("revised_date")
            ),

            "original_page": action.get(
                "original_page",
                date_record.get("original_page")
            ),

            "revised_page": action.get(
                "revised_page",
                date_record.get("revised_page")
            ),

            "supplier_impact": action.get("supplier_impact"),

            "priority": priority,

            "recommended_action": action.get(
                "recommended_action"
            ),

            "original_evidence_status": (
                original_evidence_status
            ),

            "revised_evidence_status": (
                revised_evidence_status
            ),

            "interpretation": date_record.get(
                "interpretation"
            )
        }

        consolidated.append(item)

    return consolidated


def main():
    print("=" * 65)
    print("SUPPLIER IMPACT CONSOLIDATION")
    print("=" * 65)

    all_recommendations = []
    successful_tenders = 0

    for tender_id in TENDER_IDS:
        recommendations = consolidate_tender(tender_id)

        if recommendations is None:
            continue

        successful_tenders += 1
        all_recommendations.extend(recommendations)

        print(f"\nTender: {tender_id}")
        print(
            f"Recommendations consolidated: "
            f"{len(recommendations)}"
        )

        for item in recommendations:
            print(
                f"  {item['event_type']} | "
                f"{item['priority']} | "
                f"{item['change_status']}"
            )

    priority_counts = Counter(
        item["priority"]
        for item in all_recommendations
    )

    status_counts = Counter(
        item["change_status"]
        for item in all_recommendations
    )

    verification_counts = Counter(
        item["original_evidence_status"]
        for item in all_recommendations
    )

    revised_verification_counts = Counter(
        item["revised_evidence_status"]
        for item in all_recommendations
    )

    summary = {
        "tenders_processed": successful_tenders,
        "total_recommendations": len(all_recommendations),
        "priority_summary": dict(priority_counts),
        "change_status_summary": dict(status_counts),
        "original_evidence_summary": dict(
            verification_counts
        ),
        "revised_evidence_summary": dict(
            revised_verification_counts
        )
    }

    final_report = {
        "report_title": "Consolidated Supplier Impact Report",

        "report_scope": (
            "Combines supplier recommendations, date-change "
            "information and source-verification results for "
            "the five processed tenders."
        ),

        "summary": summary,

        "supplier_recommendations": all_recommendations,

        "limitations": [
            "Priority levels are preliminary rule-based categories.",
            "Recommendations are decision-support suggestions, "
            "not official procurement advice.",
            "NOT_MENTIONED_IN_CORRIGENDUM does not mean unchanged "
            "or deleted.",
            "Source verification checks extracted text and page "
            "references, not complete legal meaning."
        ]
    }

    json_output = (
        CHANGES_DIR /
        "all_tenders_supplier_impact_report.json"
    )

    with open(json_output, "w", encoding="utf-8") as file:
        json.dump(
            final_report,
            file,
            indent=4,
            ensure_ascii=False
        )

    csv_output = (
        CHANGES_DIR /
        "all_tenders_supplier_impact.csv"
    )

    if all_recommendations:
        fieldnames = list(all_recommendations[0].keys())

        with open(
            csv_output,
            "w",
            newline="",
            encoding="utf-8-sig"
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=fieldnames
            )

            writer.writeheader()
            writer.writerows(all_recommendations)

    print("\n" + "=" * 65)
    print("FINAL CONSOLIDATION SUMMARY")
    print("=" * 65)

    print(f"Tenders processed: {successful_tenders}/5")
    print(
        f"Total recommendations: "
        f"{len(all_recommendations)}"
    )

    print("\nPriority Summary:")

    for priority, count in sorted(priority_counts.items()):
        print(f"{priority}: {count}")

    print("\nChange Status Summary:")

    for status, count in sorted(status_counts.items()):
        print(f"{status}: {count}")

    print(f"\nJSON saved: {json_output.name}")
    print(f"CSV saved: {csv_output.name}")

    print("\nConsolidation process completed.")


if __name__ == "__main__":
    main()
