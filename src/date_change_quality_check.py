
import json
from pathlib import Path
from datetime import datetime

CHANGES_DIR = Path("data/processed/changes")

TENDER_COUNT = 5

DATE_FORMATS = [
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d-%m-%Y",
    "%d/%m/%Y",
]


def load_json(path):
    if not path.exists():
        return None

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def parse_date(value):
    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), date_format)
        except ValueError:
            continue

    return None


def event_exists(events, date_value, page_value):
    for event in events:
        if (
            event.get("date") == date_value
            and event.get("page") == page_value
        ):
            return True

    return False


def check_tender(tender_id):
    issues = []
    checked = 0

    report_path = CHANGES_DIR / (
        f"{tender_id}_date_change_report.json"
    )

    original_path = CHANGES_DIR / (
        f"{tender_id}_original_event_inventory.json"
    )

    revised_path = CHANGES_DIR / (
        f"{tender_id}_revised_event_inventory.json"
    )

    report = load_json(report_path)
    original_data = load_json(original_path)
    revised_data = load_json(revised_path)

    if report is None:
        return 0, [f"Missing report: {report_path}"]

    if original_data is None:
        return 0, [f"Missing original inventory: {original_path}"]

    if revised_data is None:
        return 0, [f"Missing revised inventory: {revised_path}"]

    original_events = original_data.get("events", [])
    revised_events = revised_data.get("events", [])

    if report.get("tender_id") != tender_id:
        issues.append("Tender ID mismatch in comparison report")

    for result in report.get("results", []):
        checked += 1

        event_type = result.get("event_type", "UNKNOWN")
        status = result.get("status")

        original = result.get("original_events", [])
        revised = result.get("revised_events", [])

        if status == "NOT_MENTIONED_IN_CORRIGENDUM":

            if revised:
                issues.append(
                    f"{event_type}: status says not mentioned, "
                    "but revised events are present"
                )

        elif status == "NEW_EVENT_IN_CORRIGENDUM":

            if original or not revised:
                issues.append(
                    f"{event_type}: invalid new-event evidence"
                )

            for event in revised:
                if not event_exists(
                    revised_events,
                    event.get("date"),
                    event.get("page")
                ):
                    issues.append(
                        f"{event_type}: revised source evidence "
                        "not found in inventory"
                    )

        elif status in ["POSTPONED", "ADVANCED", "UNCHANGED"]:

            old_date = result.get("original_date")
            new_date = result.get("revised_date")

            old_page = result.get("original_page")
            new_page = result.get("revised_page")

            old_value = parse_date(old_date) if old_date else None
            new_value = parse_date(new_date) if new_date else None

            if old_value is None or new_value is None:
                issues.append(
                    f"{event_type}: missing or invalid comparison dates"
                )
                continue

            if not event_exists(original_events, old_date, old_page):
                issues.append(
                    f"{event_type}: original date/page not found "
                    "in original inventory"
                )

            if not event_exists(revised_events, new_date, new_page):
                issues.append(
                    f"{event_type}: revised date/page not found "
                    "in revised inventory"
                )

            expected_status = (
                "UNCHANGED"
                if old_value == new_value
                else "POSTPONED"
                if new_value > old_value
                else "ADVANCED"
            )

            if status != expected_status:
                issues.append(
                    f"{event_type}: incorrect status. "
                    f"Expected {expected_status}, got {status}"
                )

        elif status == "MANUAL_REVIEW_REQUIRED":
            print(
                f"  MANUAL REVIEW: {event_type}"
            )

        else:
            issues.append(
                f"{event_type}: unknown status '{status}'"
            )

    return checked, issues


total_checked = 0
total_issues = 0

print("\n" + "=" * 60)
print("TENDER DATE CHANGE QUALITY CHECK")
print("=" * 60)

for number in range(1, TENDER_COUNT + 1):

    tender_id = f"TENDER_{number:03d}"

    checked, issues = check_tender(tender_id)

    total_checked += checked
    total_issues += len(issues)

    print("\nTender:", tender_id)
    print("Comparison records checked:", checked)

    if issues:
        print("Status: ISSUES FOUND")

        for issue in issues:
            print(" -", issue)
    else:
        print("Status: PASSED")

    output = {
        "tender_id": tender_id,
        "comparison_records_checked": checked,
        "issue_count": len(issues),
        "status": "PASSED" if not issues else "ISSUES_FOUND",
        "issues": issues
    }

    output_path = CHANGES_DIR / (
        f"{tender_id}_date_quality_check.json"
    )

    output_path.write_text(
        json.dumps(output, indent=4),
        encoding="utf-8"
    )

    print("Saved:", output_path)


print("\n" + "=" * 60)
print("FINAL QUALITY SUMMARY")
print("=" * 60)

print("Total comparison records:", total_checked)
print("Total issues:", total_issues)

if total_issues == 0:
    print("Overall result: ALL CHECKS PASSED")
else:
    print("Overall result: REVIEW REQUIRED")

print("\nQuality-check process completed.")
