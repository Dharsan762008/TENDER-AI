
import json
import csv
from pathlib import Path
from collections import Counter


BASE_DIR = Path(__file__).resolve().parent.parent
CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"

JSON_FILE = CHANGES_DIR / "all_tenders_supplier_impact_report.json"
CSV_FILE = CHANGES_DIR / "all_tenders_supplier_impact.csv"

OUTPUT_FILE = CHANGES_DIR / "final_report_quality_check.json"

EXPECTED_TENDERS = {
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005"
}

REQUIRED_FIELDS = [
    "tender_id",
    "event_type",
    "change_status",
    "priority",
    "recommended_action",
    "original_evidence_status",
    "revised_evidence_status"
]

VALID_EVIDENCE_STATUSES = {
    "VERIFIED",
    "NOT_APPLICABLE",
    "NOT_AVAILABLE",
    "NO_PAGE_REFERENCE",
    "INVALID_PAGE_REFERENCE",
    "PAGE_NOT_FOUND",
    "DATE_NOT_FOUND",
    "DATE_NOT_PROVIDED"
}


def load_json():
    if not JSON_FILE.exists():
        print("ERROR: Consolidated JSON file not found.")
        return None

    try:
        with open(JSON_FILE, "r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        print(f"JSON ERROR: {error}")
        return None


def load_csv():
    if not CSV_FILE.exists():
        print("ERROR: Consolidated CSV file not found.")
        return None

    try:
        with open(
            CSV_FILE,
            "r",
            encoding="utf-8-sig",
            newline=""
        ) as file:
            return list(csv.DictReader(file))
    except (OSError, csv.Error) as error:
        print(f"CSV ERROR: {error}")
        return None


def validate_tenders(records, issues):
    found_tenders = {
        item.get("tender_id")
        for item in records
    }

    missing = EXPECTED_TENDERS - found_tenders
    unexpected = found_tenders - EXPECTED_TENDERS

    if missing:
        issues.append(
            f"Missing tenders: {sorted(missing)}"
        )

    if unexpected:
        issues.append(
            f"Unexpected tenders: {sorted(unexpected)}"
        )

    return found_tenders


def validate_duplicates(records, issues):
    seen = set()
    duplicates = []

    for item in records:
        key = (
            item.get("tender_id"),
            item.get("event_type")
        )

        if key in seen:
            duplicates.append(key)
        else:
            seen.add(key)

    if duplicates:
        issues.append(
            f"Duplicate tender/event combinations: {duplicates}"
        )

    return len(duplicates)


def validate_required_fields(records, issues):
    missing_count = 0

    for index, item in enumerate(records, start=1):
        for field in REQUIRED_FIELDS:
            value = item.get(field)

            if value is None or (
                isinstance(value, str) and not value.strip()
            ):
                issues.append(
                    f"Record {index}: missing required field '{field}'"
                )
                missing_count += 1

    return missing_count


def validate_evidence(records, issues):
    invalid_count = 0

    for index, item in enumerate(records, start=1):

        for field in [
            "original_evidence_status",
            "revised_evidence_status"
        ]:

            status = item.get(field)

            if status not in VALID_EVIDENCE_STATUSES:
                issues.append(
                    f"Record {index}: invalid {field}: {status}"
                )
                invalid_count += 1

    return invalid_count


def validate_summary(data, records, issues):
    summary = data.get("summary", {})

    expected_total = summary.get("total_recommendations")

    if expected_total != len(records):
        issues.append(
            "Summary recommendation count does not match actual records."
        )

    actual_priorities = Counter(
        item.get("priority") for item in records
    )

    reported_priorities = summary.get(
        "priority_summary", {}
    )

    if dict(actual_priorities) != reported_priorities:
        issues.append(
            "Priority summary does not match recommendation records."
        )

    actual_tenders = {
        item.get("tender_id") for item in records
    }

    if summary.get("tenders_processed") != len(actual_tenders):
        issues.append(
            "Tenders processed count does not match actual records."
        )

    return actual_priorities


def validate_csv(records, csv_records, issues):
    if len(records) != len(csv_records):
        issues.append(
            "JSON and CSV record counts do not match."
        )
        return False

    def normalize(item):
        return {
            key: "" if value is None else str(value)
            for key, value in item.items()
        }

    json_rows = sorted(
        [normalize(item) for item in records],
        key=lambda item: (
            item["tender_id"],
            item["event_type"]
        )
    )

    csv_rows = sorted(
        [normalize(item) for item in csv_records],
        key=lambda item: (
            item["tender_id"],
            item["event_type"]
        )
    )

    if json_rows != csv_rows:
        issues.append(
            "JSON and CSV contents do not match."
        )
        return False

    return True


def main():
    print("=" * 65)
    print("FINAL REPORT QUALITY VALIDATION")
    print("=" * 65)

    data = load_json()
    csv_records = load_csv()

    if data is None or csv_records is None:
        print("Validation stopped because an input file is missing.")
        return

    records = data.get("supplier_recommendations", [])
    issues = []

    print(f"\nJSON recommendations: {len(records)}")
    print(f"CSV records: {len(csv_records)}")

    found_tenders = validate_tenders(records, issues)

    duplicate_count = validate_duplicates(records, issues)

    missing_field_count = validate_required_fields(
        records,
        issues
    )

    invalid_evidence_count = validate_evidence(
        records,
        issues
    )

    priority_counts = validate_summary(
        data,
        records,
        issues
    )

    csv_match = validate_csv(
        records,
        csv_records,
        issues
    )

    overall_status = "PASSED" if not issues else "FAILED"

    quality_report = {
        "report_title": "Final Report Quality Validation",
        "tenders_found": sorted(
            str(item) for item in found_tenders
        ),
        "recommendations_checked": len(records),
        "csv_records_checked": len(csv_records),
        "duplicate_count": duplicate_count,
        "missing_field_count": missing_field_count,
        "invalid_evidence_count": invalid_evidence_count,
        "json_csv_match": csv_match,
        "priority_summary": dict(priority_counts),
        "issue_count": len(issues),
        "status": overall_status,
        "issues": issues
    }

    with open(
        OUTPUT_FILE,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            quality_report,
            file,
            indent=4,
            ensure_ascii=False
        )

    print("\nVALIDATION RESULTS")
    print("-" * 65)
    print(f"Tenders found: {len(found_tenders)}/5")
    print(f"Recommendations checked: {len(records)}")
    print(f"CSV records checked: {len(csv_records)}")
    print(f"Duplicates: {duplicate_count}")
    print(f"Missing fields: {missing_field_count}")
    print(f"Invalid evidence statuses: {invalid_evidence_count}")
    print(f"JSON and CSV match: {csv_match}")

    print("\nPriority Summary:")

    for priority, count in sorted(priority_counts.items()):
        print(f"{priority}: {count}")

    print("\nTotal issues:", len(issues))
    print("Overall status:", overall_status)

    if issues:
        print("\nISSUES FOUND:")

        for issue in issues:
            print("-", issue)

    print(f"\nSaved: {OUTPUT_FILE.name}")
    print("\nFinal report validation completed.")


if __name__ == "__main__":
    main()
