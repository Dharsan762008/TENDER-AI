
import json
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"

TENDER_IDS = [
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005"
]


def load_json(file_path):
    if not file_path or not file_path.exists():
        return None

    try:
        with open(file_path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError) as error:
        print(f"ERROR reading {file_path.name}: {error}")
        return None


def extract_event_records(data, required_keys):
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


def get_first_value(data, possible_keys):
    if not isinstance(data, dict):
        return None

    for key in possible_keys:
        if data.get(key) is not None:
            return data[key]

    return None


def get_event_evidence(events):
    evidence = []

    if not isinstance(events, list):
        return evidence

    for event in events:
        if not isinstance(event, dict):
            continue

        evidence.append({
            "date": get_first_value(
                event,
                ["datetime", "date_time", "date", "date_text", "value"]
            ),
            "time": event.get("time"),
            "page": event.get("page"),
            "label": event.get("label"),
            "event_type": event.get("event_type")
        })

    return evidence


def get_quality_status(data):
    if not isinstance(data, dict):
        return "NOT_FOUND"

    status = data.get("status")

    if isinstance(status, str):
        normalized = status.strip().upper()

        if normalized in ["PASSED", "FAILED"]:
            return normalized

    return "STATUS_NOT_IDENTIFIED"


def find_quality_file(tender_id, quality_type):
    if quality_type == "date":
        file_path = (
            CHANGES_DIR /
            f"{tender_id}_date_quality_check.json"
        )
    else:
        file_path = (
            CHANGES_DIR /
            f"{tender_id}_supplier_action_quality.json"
        )

    return file_path if file_path.exists() else None


def build_interpretation(record):
    status = str(record.get("status", "")).upper()
    event_type = record.get("event_type", "")

    original_events = record.get("original_events", [])
    revised_events = record.get("revised_events", [])

    if status == "NOT_MENTIONED_IN_CORRIGENDUM":

        if original_events and not revised_events:
            return (
                "This event appears in the original tender, "
                "but no direct revised counterpart was identified "
                "in the corrigendum. Manual review is required. "
                "It must not be treated as deleted."
            )

        return (
            "This event was not identified in the corrigendum. "
            "Its absence does not prove that the original requirement "
            "is unchanged, deleted, or cancelled."
        )

    if status == "POSTPONED":
        return (
            "The revised event date/time is later than the original."
        )

    if status == "ADVANCED":
        return (
            "The revised event date/time is earlier than the original."
        )

    if status == "UNCHANGED":
        return (
            "The compared event date/time is unchanged."
        )

    return (
        f"The event '{event_type}' requires manual interpretation "
        "using its source evidence."
    )


def create_unified_report(tender_id):

    date_file = (
        CHANGES_DIR /
        f"{tender_id}_date_change_report.json"
    )

    action_file = (
        CHANGES_DIR /
        f"{tender_id}_supplier_actions.json"
    )

    date_data = load_json(date_file)
    action_data = load_json(action_file)

    if date_data is None or action_data is None:
        print(f"ERROR: Required input report missing for {tender_id}")
        return False

    # Extract only actual comparison records.
    date_records = extract_event_records(
        date_data,
        {"event_type", "status"}
    )

    # Extract only actual supplier recommendations.
    action_records = extract_event_records(
        action_data,
        {"event_type", "recommended_action"}
    )

    action_lookup = {}

    for action in action_records:
        event_type = action.get("event_type")

        if event_type:
            action_lookup[event_type] = action

    unified_events = []

    for record in date_records:

        event_type = record.get("event_type")
        action = action_lookup.get(event_type, {})

        original_events = record.get("original_events", [])
        revised_events = record.get("revised_events", [])

        event_report = {
            "event_type": event_type,
            "status": record.get("status", "UNKNOWN"),

            "interpretation": build_interpretation(record),

            "original_date": record.get("original_date"),
            "revised_date": record.get("revised_date"),

            "time_difference_hours": record.get(
                "time_difference_hours"
            ),

            "original_page": record.get("original_page"),
            "revised_page": record.get("revised_page"),

            "original_evidence": get_event_evidence(
                original_events
            ),

            "revised_evidence": get_event_evidence(
                revised_events
            ),

            "supplier_impact": action.get("supplier_impact"),
            "priority": action.get("priority"),
            "recommended_action": action.get("recommended_action")
        }

        unified_events.append(event_report)

    # Load quality-check reports.
    date_quality_file = find_quality_file(
        tender_id, "date"
    )

    supplier_quality_file = find_quality_file(
        tender_id, "supplier"
    )

    date_quality_data = load_json(date_quality_file)
    supplier_quality_data = load_json(supplier_quality_file)

    date_quality_status = get_quality_status(
        date_quality_data
    )

    supplier_quality_status = get_quality_status(
        supplier_quality_data
    )

    if (
        date_quality_status == "PASSED"
        and supplier_quality_status == "PASSED"
    ):
        overall_quality = "PASSED"

    elif (
        date_quality_status == "FAILED"
        or supplier_quality_status == "FAILED"
    ):
        overall_quality = "FAILED"

    else:
        overall_quality = "INCOMPLETE_OR_UNCONFIRMED"

    report = {
        "tender_id": tender_id,

        "report_title": "Unified Tender Intelligence Report",

        "report_scope": {
            "original_document": "Full original tender",
            "revised_document": "Corrigendum/change notice",

            "comparison_method": (
                "Compare identified event fields in the original "
                "tender against corresponding information "
                "in the corrigendum."
            ),

            "important_limitation": (
                "The corrigendum is not treated as a complete "
                "replacement tender. Events not mentioned in it "
                "must not automatically be classified as unchanged "
                "or deleted."
            )
        },

        "total_events_analyzed": len(unified_events),

        "date_changes": unified_events,

        "quality_checks": {
            "date_quality_status": date_quality_status,

            "supplier_action_quality_status": (
                supplier_quality_status
            ),

            "overall_quality_status": overall_quality,

            "quality_check_limitation": (
                "These checks assess internal consistency of "
                "generated data. They do not independently prove "
                "legal or semantic correctness."
            )
        }
    }

    output_file = (
        CHANGES_DIR /
        f"{tender_id}_unified_intelligence_report.json"
    )

    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(
            report,
            file,
            indent=4,
            ensure_ascii=False
        )

    print(f"\nTender: {tender_id}")
    print(f"Events combined: {len(unified_events)}")
    print(f"Date quality: {date_quality_status}")
    print(f"Supplier quality: {supplier_quality_status}")
    print(f"Overall quality: {overall_quality}")
    print(f"Saved: {output_file.name}")

    return True


def main():

    print("=" * 60)
    print("UNIFIED TENDER INTELLIGENCE REPORT")
    print("=" * 60)

    successful = 0

    for tender_id in TENDER_IDS:
        if create_unified_report(tender_id):
            successful += 1

    print("\n" + "=" * 60)
    print("FINAL SUMMARY")
    print("=" * 60)

    print(
        f"Tenders processed: {successful}/{len(TENDER_IDS)}"
    )

    if successful == len(TENDER_IDS):
        print("All unified reports generated successfully.")
    else:
        print("Some reports could not be generated.")


if __name__ == "__main__":
    main()
