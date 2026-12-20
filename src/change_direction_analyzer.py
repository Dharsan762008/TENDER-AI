
from pathlib import Path
import json
import csv
from datetime import datetime

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_FILE = (
    BASE_DIR / "data" / "processed" / "changes"
    / "field_value_comparison.json"
)

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "changes"

JSON_OUTPUT = OUTPUT_DIR / "change_direction_analysis.json"
CSV_OUTPUT = OUTPUT_DIR / "change_direction_analysis.csv"


def parse_date(value):
    if not value:
        return None

    value = str(value).strip()

    formats = [
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue

    return None


def analyze_direction(record):
    original = parse_date(record.get("original_value"))
    revised = parse_date(record.get("revised_value"))

    result = {
        "tender_id": record.get("tender_id"),
        "field": record.get("field"),
        "original_value": record.get("original_value"),
        "revised_value": record.get("revised_value"),
        "change_status": record.get("change_status"),
        "direction": "MANUAL_REVIEW",
        "difference_hours": None,
        "additional_date_review_required": record.get(
            "additional_date_review_required", False
        ),
        "review_status": "REQUIRES_VERIFICATION"
    }

    if original is None or revised is None:
        return result

    difference_seconds = (revised - original).total_seconds()
    difference_hours = difference_seconds / 3600

    if difference_seconds > 0:
        direction = "POSTPONED"
    elif difference_seconds < 0:
        direction = "ADVANCED"
    else:
        direction = "UNCHANGED"

    result["direction"] = direction
    result["difference_hours"] = round(difference_hours, 2)

    if result["additional_date_review_required"]:
        result["review_status"] = "ADDITIONAL_DATE_REVIEW_REQUIRED"
    else:
        result["review_status"] = "STANDARD_VERIFICATION_REQUIRED"

    return result


def main():
    print("=" * 65)
    print("TENDER AI - CHANGE DIRECTION ANALYZER")
    print("=" * 65)

    if not INPUT_FILE.exists():
        print("\nERROR: Input file not found.")
        print("Run: python src/field_value_comparator.py")
        return

    with open(INPUT_FILE, "r", encoding="utf-8") as file:
        records = json.load(file)

    results = []

    for record in records:
        result = analyze_direction(record)
        results.append(result)

        print("\n" + "-" * 55)
        print("Tender:", result["tender_id"])
        print("Original:", result["original_value"])
        print("Revised:", result["revised_value"])
        print("Direction:", result["direction"])
        print("Difference hours:", result["difference_hours"])
        print("Review:", result["review_status"])

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    with open(JSON_OUTPUT, "w", encoding="utf-8") as file:
        json.dump(results, file, indent=4, ensure_ascii=False)

    if results:
        with open(
            CSV_OUTPUT,
            "w",
            newline="",
            encoding="utf-8-sig"
        ) as file:
            writer = csv.DictWriter(
                file,
                fieldnames=list(results[0].keys())
            )
            writer.writeheader()
            writer.writerows(results)

    postponed = sum(
        1 for item in results
        if item["direction"] == "POSTPONED"
    )

    advanced = sum(
        1 for item in results
        if item["direction"] == "ADVANCED"
    )

    unchanged = sum(
        1 for item in results
        if item["direction"] == "UNCHANGED"
    )

    manual = sum(
        1 for item in results
        if item["direction"] == "MANUAL_REVIEW"
    )

    print("\n" + "=" * 65)
    print("CHANGE DIRECTION SUMMARY")
    print("=" * 65)
    print("Total records:", len(results))
    print("Postponed:", postponed)
    print("Advanced:", advanced)
    print("Unchanged:", unchanged)
    print("Manual review:", manual)

    print("\nJSON:", JSON_OUTPUT)
    print("CSV:", CSV_OUTPUT)

    print("\nNote:")
    print("Positive hours = deadline moved later.")
    print("Negative hours = deadline moved earlier.")
    print("Additional dates still require manual verification.")
    print("This analysis does not make a final procurement decision.")

    print("\nChange direction analysis completed!")


if __name__ == "__main__":
    main()
