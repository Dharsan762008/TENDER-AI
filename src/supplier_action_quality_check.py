
import json
import csv
from pathlib import Path

CHANGES_DIR = Path("data/processed/changes")
TENDER_COUNT = 5


def load_json(path):
    if not path.exists():
        return None

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def expected_priority(result):

    event_type = result.get("event_type")
    status = result.get("status")

    if event_type == "FORMAL_PREBID":
        mapping = {
            "ADVANCED": "HIGH",
            "POSTPONED": "MEDIUM",
            "UNCHANGED": "LOW"
        }
        return mapping.get(status, "MANUAL_REVIEW")

    if event_type in ["BID_SUBMISSION_END", "BID_OPENING"]:
        if status == "NOT_MENTIONED_IN_CORRIGENDUM":
            return "VERIFY"

        if status in ["POSTPONED", "ADVANCED", "UNCHANGED"]:
            return "HIGH"

    if event_type == "ADDITIONAL_PREBID_REFERENCE":
        original = result.get("original_events", [])
        revised = result.get("revised_events", [])

        if not original and not revised:
            return "NOT_APPLICABLE"

        return "MANUAL_REVIEW"

    return "MANUAL_REVIEW"


def check_tender(tender_id):

    issues = []

    report_path = CHANGES_DIR / (
        f"{tender_id}_date_change_report.json"
    )

    action_path = CHANGES_DIR / (
        f"{tender_id}_supplier_actions.json"
    )

    report = load_json(report_path)
    actions = load_json(action_path)

    if report is None:
        return 0, ["Date change report missing"]

    if actions is None:
        return 0, ["Supplier action report missing"]

    source_results = report.get("results", [])
    recommendations = actions.get("recommendations", [])

    if actions.get("tender_id") != tender_id:
        issues.append("Tender ID mismatch")

    if len(source_results) != len(recommendations):
        issues.append(
            "Number of recommendations does not match "
            "the number of detected events"
        )

    source_map = {
        item.get("event_type"): item
        for item in source_results
    }

    checked = 0

    for item in recommendations:

        checked += 1

        event_type = item.get("event_type")
        source = source_map.get(event_type)

        if source is None:
            issues.append(
                f"{event_type}: no matching source event"
            )
            continue

        if item.get("status") != source.get("status"):
            issues.append(
                f"{event_type}: status does not match source"
            )

        priority = item.get("priority")
        expected = expected_priority(source)

        if priority != expected:
            issues.append(
                f"{event_type}: expected priority {expected}, "
                f"found {priority}"
            )

        if not item.get("supplier_impact"):
            issues.append(
                f"{event_type}: supplier impact is missing"
            )

        if not item.get("recommended_action"):
            issues.append(
                f"{event_type}: recommended action is missing"
            )

    return checked, issues


total_checked = 0
total_issues = 0

print("\n" + "=" * 60)
print("SUPPLIER ACTION QUALITY CHECK")
print("=" * 60)

for number in range(1, TENDER_COUNT + 1):

    tender_id = f"TENDER_{number:03d}"

    checked, issues = check_tender(tender_id)

    total_checked += checked
    total_issues += len(issues)

    status = "PASSED" if not issues else "ISSUES_FOUND"

    output = {
        "tender_id": tender_id,
        "recommendations_checked": checked,
        "issue_count": len(issues),
        "status": status,
        "issues": issues
    }

    output_path = CHANGES_DIR / (
        f"{tender_id}_supplier_action_quality.json"
    )

    output_path.write_text(
        json.dumps(output, indent=4),
        encoding="utf-8"
    )

    print("\nTender:", tender_id)
    print("Recommendations checked:", checked)
    print("Status:", status)

    for issue in issues:
        print(" -", issue)

    print("Saved:", output_path)


# Validate consolidated CSV
csv_path = CHANGES_DIR / "all_supplier_actions.csv"

csv_count = 0
csv_issues = []

if csv_path.exists():

    with open(
        csv_path,
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as file:

        reader = csv.DictReader(file)
        csv_rows = list(reader)
        csv_count = len(csv_rows)

    if csv_count != total_checked:
        csv_issues.append(
            f"CSV has {csv_count} rows; expected {total_checked}"
        )

    for row in csv_rows:
        if not row.get("tender_id") or not row.get("event_type"):
            csv_issues.append("CSV contains a missing tender ID or event type")
            break

else:
    csv_issues.append("Consolidated supplier action CSV is missing")


total_issues += len(csv_issues)

print("\n" + "=" * 60)
print("FINAL QUALITY SUMMARY")
print("=" * 60)

print("Recommendations checked:", total_checked)
print("CSV records checked:", csv_count)
print("Total issues:", total_issues)

for issue in csv_issues:
    print(" -", issue)

if total_issues == 0:
    print("Overall result: ALL CHECKS PASSED")
else:
    print("Overall result: REVIEW REQUIRED")

print("\nQuality-check process completed.")
