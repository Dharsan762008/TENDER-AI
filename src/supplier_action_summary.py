
import csv
import json
from pathlib import Path

CHANGES_DIR = Path("data/processed/changes")

OUTPUT_FILE = CHANGES_DIR / "all_supplier_actions.csv"

TENDER_COUNT = 5

FIELDNAMES = [
    "tender_id",
    "event_type",
    "status",
    "priority",
    "original_date",
    "revised_date",
    "original_page",
    "revised_page",
    "supplier_impact",
    "recommended_action"
]

all_rows = []


def load_json(path):
    if not path.exists():
        return None

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


for number in range(1, TENDER_COUNT + 1):

    tender_id = f"TENDER_{number:03d}"

    input_path = CHANGES_DIR / (
        f"{tender_id}_supplier_actions.json"
    )

    data = load_json(input_path)

    if data is None:
        print("Missing supplier action file:", tender_id)
        continue

    for item in data.get("recommendations", []):

        row = {
            "tender_id": tender_id,
            "event_type": item.get("event_type", ""),
            "status": item.get("status", ""),
            "priority": item.get("priority", ""),
            "original_date": item.get("original_date", ""),
            "revised_date": item.get("revised_date", ""),
            "original_page": item.get("original_page", ""),
            "revised_page": item.get("revised_page", ""),
            "supplier_impact": item.get("supplier_impact", ""),
            "recommended_action": item.get(
                "recommended_action", ""
            )
        }

        all_rows.append(row)


CHANGES_DIR.mkdir(parents=True, exist_ok=True)

with open(
    OUTPUT_FILE,
    "w",
    newline="",
    encoding="utf-8-sig"
) as file:

    writer = csv.DictWriter(
        file,
        fieldnames=FIELDNAMES
    )

    writer.writeheader()
    writer.writerows(all_rows)


# Calculate summary counts
priority_counts = {}

for row in all_rows:
    priority = row["priority"]

    priority_counts[priority] = (
        priority_counts.get(priority, 0) + 1
    )


print("\n" + "=" * 60)
print("CONSOLIDATED SUPPLIER ACTION SUMMARY")
print("=" * 60)

print(
    "Tenders processed:",
    len(set(row["tender_id"] for row in all_rows))
)

print("Total recommendations:", len(all_rows))

print("\nPriority Summary:")

for priority, count in sorted(priority_counts.items()):
    print(f"{priority}: {count}")

print("\nTender-wise recommendation count:")

for number in range(1, TENDER_COUNT + 1):
    tender_id = f"TENDER_{number:03d}"

    count = sum(
        1 for row in all_rows
        if row["tender_id"] == tender_id
    )

    print(tender_id, ":", count)


print("\nCSV saved:", OUTPUT_FILE)
print("Supplier action summary completed.")
