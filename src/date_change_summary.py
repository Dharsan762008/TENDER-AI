
import csv
import json
from pathlib import Path

CHANGES_DIR = Path("data/processed/changes")

OUTPUT_FILE = CHANGES_DIR / "all_tender_date_changes.csv"


def load_json(path):
    if not path.exists():
        return None

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


rows = []

for number in range(1, 6):

    tender_id = f"TENDER_{number:03d}"

    report_path = CHANGES_DIR / (
        f"{tender_id}_date_change_report.json"
    )

    quality_path = CHANGES_DIR / (
        f"{tender_id}_date_quality_check.json"
    )

    report = load_json(report_path)
    quality = load_json(quality_path)

    if report is None or quality is None:
        print("Missing report for:", tender_id)
        continue

    quality_status = quality.get("status", "UNKNOWN")

    for result in report.get("results", []):

        original_events = result.get("original_events", [])
        revised_events = result.get("revised_events", [])

        original_date = result.get("original_date", "")
        revised_date = result.get("revised_date", "")

        original_page = result.get("original_page", "")
        revised_page = result.get("revised_page", "")

        if not original_date and original_events:
            original_date = original_events[0].get("date", "")

        if not revised_date and revised_events:
            revised_date = revised_events[0].get("date", "")

        if not original_page and original_events:
            original_page = original_events[0].get("page", "")

        if not revised_page and revised_events:
            revised_page = revised_events[0].get("page", "")

        difference = result.get("time_difference_hours", "")

        if result.get("status") == "NOT_MENTIONED_IN_CORRIGENDUM":
            interpretation = (
                "Not mentioned in corrigendum; "
                "do not assume unchanged or deleted"
            )
        elif result.get("status") == "POSTPONED":
            interpretation = "Revised event is later than original"
        elif result.get("status") == "ADVANCED":
            interpretation = "Revised event is earlier than original"
        elif result.get("status") == "UNCHANGED":
            interpretation = "Original and revised dates match"
        elif result.get("status") == "NEW_EVENT_IN_CORRIGENDUM":
            interpretation = "New event appears in corrigendum"
        else:
            interpretation = "Manual review required"

        rows.append({
            "tender_id": tender_id,
            "event_type": result.get("event_type", ""),
            "status": result.get("status", ""),
            "original_date": original_date,
            "revised_date": revised_date,
            "time_difference_hours": difference,
            "original_page": original_page,
            "revised_page": revised_page,
            "quality_check": quality_status,
            "interpretation": interpretation
        })


CHANGES_DIR.mkdir(parents=True, exist_ok=True)

fieldnames = [
    "tender_id",
    "event_type",
    "status",
    "original_date",
    "revised_date",
    "time_difference_hours",
    "original_page",
    "revised_page",
    "quality_check",
    "interpretation"
]

with open(
    OUTPUT_FILE,
    "w",
    newline="",
    encoding="utf-8-sig"
) as file:

    writer = csv.DictWriter(
        file,
        fieldnames=fieldnames
    )

    writer.writeheader()
    writer.writerows(rows)


print("\n" + "=" * 60)
print("CONSOLIDATED DATE CHANGE SUMMARY")
print("=" * 60)

print("Total tenders processed:", len(set(
    row["tender_id"] for row in rows
)))

print("Total event records:", len(rows))

for row in rows:
    print(
        row["tender_id"],
        "|",
        row["event_type"],
        "|",
        row["status"]
    )

print("\nCSV saved:", OUTPUT_FILE)
print("Summary generation completed.")
