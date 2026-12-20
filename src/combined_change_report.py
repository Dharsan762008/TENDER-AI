
import json
from pathlib import Path

CHANGE_DIR = Path("data/processed/changes")

def load_json(path):
    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)

def create_combined_report(tender_id):
    prebid_path = CHANGE_DIR / f"{tender_id}_prebid_changes.json"
    deadline_path = CHANGE_DIR / f"{tender_id}_deadline_changes.json"

    if not prebid_path.exists():
        print(f"Missing pre-bid file: {prebid_path}")
        return None

    if not deadline_path.exists():
        print(f"Missing deadline file: {deadline_path}")
        return None

    prebid_data = load_json(prebid_path)
    deadline_data = load_json(deadline_path)

    report = {
        "tender_id": tender_id,
        "report_type": "COMBINED_TENDER_CHANGE_REPORT",

        "prebid_change": {
            "category": prebid_data.get("change_category"),
            "original_evidence": prebid_data.get("original_evidence", []),
            "revised_evidence": prebid_data.get("revised_evidence", []),
            "comparison": prebid_data.get("comparison", {})
        },

        "deadline_changes": deadline_data.get(
            "deadline_comparison", {}
        ),

        "revised_deadline_mentions": deadline_data.get(
            "revised_deadline_mentions", []
        ),

        "warnings": [
            "Pre-bid extraction must be manually checked against the source PDFs.",
            "A deadline not mentioned in the corrigendum must not be treated as unchanged.",
            "This report identifies extracted changes; it does not replace official tender verification."
        ]
    }

    output_path = CHANGE_DIR / f"{tender_id}_combined_change_report.json"

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(report, file, indent=4, ensure_ascii=False)

    print(f"\nTender: {tender_id}")

    comparison = report["prebid_change"]["comparison"]
    print("Pre-bid status:", comparison.get("status", "NOT_AVAILABLE"))
    print("Original:", comparison.get("original_datetime", "N/A"))
    print("Revised:", comparison.get("revised_datetime", "N/A"))

    for field, details in report["deadline_changes"].items():
        print(f"{field}: {details.get('status', 'NOT_AVAILABLE')}")

    print("Saved:", output_path)

    return report


def main():
    tender_ids = sorted(
        path.name.replace("_prebid_changes.json", "")
        for path in CHANGE_DIR.glob("*_prebid_changes.json")
    )

    if not tender_ids:
        print("No pre-bid change files found.")
        return

    successful = 0

    for tender_id in tender_ids:
        result = create_combined_report(tender_id)
        if result is not None:
            successful += 1

    print("\n" + "=" * 45)
    print("COMBINED REPORT GENERATION COMPLETED")
    print("Reports created:", successful)
    print("=" * 45)


if __name__ == "__main__":
    main()
