
import json
import re
from pathlib import Path
from datetime import datetime

CHANGES_DIR = Path("data/processed/changes")

EVENT_TYPES = [
    "BID_SUBMISSION_END",
    "BID_OPENING",
    "FORMAL_PREBID",
    "ADDITIONAL_PREBID_REFERENCE",
]

DATE_FORMATS = [
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d-%m-%Y",
    "%d/%m/%Y",
]


def load_inventory(tender_id, document_type):
    path = CHANGES_DIR / (
        f"{tender_id}_{document_type}_event_inventory.json"
    )

    if not path.exists():
        print("Missing inventory:", path)
        return []

    with open(path, "r", encoding="utf-8") as file:
        data = json.load(file)

    return data.get("events", [])


def parse_date(value):
    value = value.strip()

    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(value, date_format)
        except ValueError:
            continue

    return None


def get_events(events, event_type):
    return [
        event for event in events
        if event["event_type"] == event_type
    ]


def compare_event(original_events, revised_events, event_type):

    original = get_events(original_events, event_type)
    revised = get_events(revised_events, event_type)

    if not revised:
        return {
            "event_type": event_type,
            "status": "NOT_MENTIONED_IN_CORRIGENDUM",
            "original_events": original,
            "revised_events": []
        }

    if not original:
        return {
            "event_type": event_type,
            "status": "NEW_EVENT_IN_CORRIGENDUM",
            "original_events": [],
            "revised_events": revised
        }

    if len(original) != 1 or len(revised) != 1:
        return {
            "event_type": event_type,
            "status": "MANUAL_REVIEW_REQUIRED",
            "reason": "Multiple matching date events found",
            "original_events": original,
            "revised_events": revised
        }

    old_date = parse_date(original[0]["date"])
    new_date = parse_date(revised[0]["date"])

    if old_date is None or new_date is None:
        return {
            "event_type": event_type,
            "status": "MANUAL_REVIEW_REQUIRED",
            "reason": "Date parsing failed",
            "original_events": original,
            "revised_events": revised
        }

    if old_date == new_date:
        status = "UNCHANGED"
    elif new_date > old_date:
        status = "POSTPONED"
    else:
        status = "ADVANCED"

    return {
        "event_type": event_type,
        "status": status,
        "original_date": original[0]["date"],
        "revised_date": revised[0]["date"],
        "original_page": original[0]["page"],
        "revised_page": revised[0]["page"],
        "time_difference_hours": (
            new_date - old_date
        ).total_seconds() / 3600
    }


for number in range(1, 6):

    tender_id = f"TENDER_{number:03d}"

    original_events = load_inventory(
        tender_id, "original"
    )

    revised_events = load_inventory(
        tender_id, "revised"
    )

    if not original_events or not revised_events:
        print("\nSkipping:", tender_id)
        continue

    results = []

    for event_type in EVENT_TYPES:
        result = compare_event(
            original_events,
            revised_events,
            event_type
        )
        results.append(result)

    report = {
        "tender_id": tender_id,
        "comparison_type": "ORIGINAL_VS_CORRIGENDUM",
        "results": results
    }

    output_path = CHANGES_DIR / (
        f"{tender_id}_date_change_report.json"
    )

    output_path.write_text(
        json.dumps(report, indent=4),
        encoding="utf-8"
    )

    print("\n" + "=" * 60)
    print("TENDER:", tender_id)
    print("=" * 60)

    for result in results:
        print(
            result["event_type"],
            ":", result["status"]
        )

        if result["status"] in [
            "POSTPONED",
            "ADVANCED",
            "UNCHANGED"
        ]:
            print(
                "  Original:", result["original_date"]
            )
            print(
                "  Revised :", result["revised_date"]
            )
            print(
                "  Difference (hours):",
                round(result["time_difference_hours"], 2)
            )

    print("Saved:", output_path)
