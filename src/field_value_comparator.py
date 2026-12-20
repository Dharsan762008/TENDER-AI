
from pathlib import Path
import json
import csv
import re
from datetime import datetime


# ============================================================
# PROJECT PATHS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_FILE = (
    BASE_DIR / "data" / "processed" / "changes"
    / "semantic_clause_matches.json"
)

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "changes"

JSON_OUTPUT = OUTPUT_DIR / "field_value_comparison.json"
CSV_OUTPUT = OUTPUT_DIR / "field_value_comparison.csv"


# ============================================================
# DATE NORMALIZATION
# ============================================================

def normalize_date(value):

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
            parsed = datetime.strptime(value, fmt)
            return parsed.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue

    return None


# ============================================================
# VALUE COMPARISON
# ============================================================

def compare_dates(original, revised):

    original_normalized = normalize_date(original)
    revised_normalized = normalize_date(revised)

    if not original_normalized or not revised_normalized:

        return {
            "comparison": "NOT_COMPARABLE",
            "original_normalized": original_normalized,
            "revised_normalized": revised_normalized
        }

    if original_normalized == revised_normalized:

        return {
            "comparison": "SAME_VALUE",
            "original_normalized": original_normalized,
            "revised_normalized": revised_normalized
        }

    return {
        "comparison": "DIFFERENT",
        "original_normalized": original_normalized,
        "revised_normalized": revised_normalized
    }


# ============================================================
# CLASSIFY CHANGE
# ============================================================

def classify_record(record):

    original_date = record.get("original_primary_date")
    revised_date = record.get("revised_primary_date")

    comparison = compare_dates(
        original_date,
        revised_date
    )

    additional_review = record.get(
        "additional_date_review_required",
        False
    )

    if comparison["comparison"] == "DIFFERENT":

        status = "MODIFIED"

    elif comparison["comparison"] == "SAME_VALUE":

        status = "SAME_VALUE"

    else:

        status = "REQUIRES_MANUAL_REVIEW"

    # Additional dates do not change the primary comparison.
    # They add a separate review warning.
    if additional_review:
        review_status = "ADDITIONAL_DATE_REVIEW_REQUIRED"

    elif status == "REQUIRES_MANUAL_REVIEW":
        review_status = "VALUE_VERIFICATION_REQUIRED"

    else:
        review_status = "STANDARD_VERIFICATION_REQUIRED"

    return {

        "tender_id": record.get("tender_id"),

        "field": "PRE_BID_DATE",

        "category": "Deadline",

        "original_page": record.get("best_original_page"),

        "revised_page": record.get("revised_page"),

        "original_value": original_date,

        "revised_value": revised_date,

        "original_normalized": comparison[
            "original_normalized"
        ],

        "revised_normalized": comparison[
            "revised_normalized"
        ],

        "value_comparison": comparison["comparison"],

        "change_status": status,

        "additional_original_dates": record.get(
            "original_additional_dates", []
        ),

        "additional_revised_dates": record.get(
            "revised_additional_dates", []
        ),

        "additional_date_review_required": additional_review,

        "review_status": review_status,

        "automatic_decision": "NOT_FINALIZED",

        "evidence_verified": False
    }


# ============================================================
# MAIN PROCESS
# ============================================================

def main():

    print("=" * 65)
    print("TENDER AI - FIELD VALUE COMPARISON")
    print("=" * 65)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    if not INPUT_FILE.exists():

        print("\nERROR: Semantic matching output not found.")
        print("Run: python src/semantic_clause_matcher.py")
        return

    with open(INPUT_FILE, "r", encoding="utf-8") as file:
        records = json.load(file)

    results = []

    for record in records:

        result = classify_record(record)

        results.append(result)

        print("\n" + "-" * 55)

        print("Tender:", result["tender_id"])

        print("Original:", result["original_value"])

        print("Revised:", result["revised_value"])

        print("Comparison:", result["value_comparison"])

        print("Change status:", result["change_status"])

        print("Manual review:", result["review_status"])

    # ========================================================
    # SAVE JSON
    # ========================================================

    with open(JSON_OUTPUT, "w", encoding="utf-8") as file:

        json.dump(
            results,
            file,
            indent=4,
            ensure_ascii=False
        )

    # ========================================================
    # SAVE CSV
    # ========================================================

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

            for result in results:

                row = result.copy()

                for key, value in row.items():

                    if isinstance(value, list):
                        row[key] = " | ".join(map(str, value))

                writer.writerow(row)

    # ========================================================
    # SUMMARY
    # ========================================================

    modified = sum(
        1 for x in results
        if x["change_status"] == "MODIFIED"
    )

    same = sum(
        1 for x in results
        if x["change_status"] == "SAME_VALUE"
    )

    manual = sum(
        1 for x in results
        if x["change_status"] == "REQUIRES_MANUAL_REVIEW"
    )

    warnings = sum(
        1 for x in results
        if x["additional_date_review_required"]
    )

    print("\n" + "=" * 65)
    print("FIELD VALUE COMPARISON SUMMARY")
    print("=" * 65)

    print("Records processed:", len(results))
    print("Modified:", modified)
    print("Same value:", same)
    print("Requires manual review:", manual)
    print("Additional date warnings:", warnings)

    print("\nJSON:", JSON_OUTPUT)
    print("CSV:", CSV_OUTPUT)

    print("\nIMPORTANT:")
    print("A different date is a detected value difference.")
    print("It is not a final legal or procurement decision.")
    print("Additional dates require manual verification.")
    print("No missing information is classified as deleted.")

    print("\nField value comparison completed!")


if __name__ == "__main__":
    main()
