
from pathlib import Path
import json
import csv

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_FILE = (
    BASE_DIR / "data" / "processed" / "changes"
    / "change_direction_analysis.json"
)

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "changes"

JSON_OUTPUT = OUTPUT_DIR / "supplier_impact_analysis.json"
CSV_OUTPUT = OUTPUT_DIR / "supplier_impact_analysis.csv"


def analyze_supplier_impact(record):

    direction = record.get("direction", "MANUAL_REVIEW")
    hours = record.get("difference_hours")
    additional_review = record.get(
        "additional_date_review_required", False
    )

    if direction == "POSTPONED":
        impact_level = "MEDIUM"
        explanation = (
            "The pre-bid deadline has moved later. "
            "The supplier should update the preparation schedule."
        )
        recommendation = (
            "Check the revised pre-bid schedule and update "
            "internal bid preparation activities."
        )

    elif direction == "ADVANCED":
        impact_level = "HIGH"
        explanation = (
            "The pre-bid deadline has moved earlier. "
            "The supplier has less time for preparation."
        )
        recommendation = (
            "Prioritize bid preparation and verify all upcoming "
            "submission requirements immediately."
        )

    elif direction == "UNCHANGED":
        impact_level = "LOW"
        explanation = (
            "The compared pre-bid date and time are unchanged."
        )
        recommendation = (
            "Continue monitoring official tender updates."
        )

    else:
        impact_level = "MANUAL_REVIEW"
        explanation = (
            "The date values could not be reliably compared."
        )
        recommendation = (
            "Open the original tender and corrigendum and "
            "verify the date manually."
        )

    if additional_review:
        impact_level = "MANUAL_REVIEW"
        explanation += (
            " Additional date information was detected "
            "and requires verification."
        )
        recommendation += (
            " Verify all additional dates against the official "
            "corrigendum before taking action."
        )

    return {
        "tender_id": record.get("tender_id"),
        "field": record.get("field"),
        "original_value": record.get("original_value"),
        "revised_value": record.get("revised_value"),
        "direction": direction,
        "difference_hours": hours,
        "impact_level": impact_level,
        "supplier_impact": explanation,
        "recommended_action": recommendation,
        "additional_date_review_required": additional_review,
        "review_status": record.get("review_status"),
        "decision_status": "PRELIMINARY_RECOMMENDATION",
        "evidence_verified": False
    }


def main():

    print("=" * 65)
    print("TENDER AI - SUPPLIER IMPACT ANALYZER")
    print("=" * 65)

    if not INPUT_FILE.exists():
        print("\nERROR: Change direction file not found.")
        print("Run: python src/change_direction_analyzer.py")
        return

    with open(INPUT_FILE, "r", encoding="utf-8") as file:
        records = json.load(file)

    results = []

    for record in records:
        result = analyze_supplier_impact(record)
        results.append(result)

        print("\n" + "-" * 55)
        print("Tender:", result["tender_id"])
        print("Direction:", result["direction"])
        print("Impact:", result["impact_level"])
        print("Difference hours:", result["difference_hours"])
        print("Supplier impact:", result["supplier_impact"])
        print("Recommended action:", result["recommended_action"])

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

    high = sum(
        1 for x in results if x["impact_level"] == "HIGH"
    )

    medium = sum(
        1 for x in results if x["impact_level"] == "MEDIUM"
    )

    low = sum(
        1 for x in results if x["impact_level"] == "LOW"
    )

    manual = sum(
        1 for x in results
        if x["impact_level"] == "MANUAL_REVIEW"
    )

    print("\n" + "=" * 65)
    print("SUPPLIER IMPACT SUMMARY")
    print("=" * 65)

    print("Total tenders:", len(results))
    print("HIGH:", high)
    print("MEDIUM:", medium)
    print("LOW:", low)
    print("MANUAL REVIEW:", manual)

    print("\nJSON:", JSON_OUTPUT)
    print("CSV:", CSV_OUTPUT)

    print("\nIMPORTANT:")
    print("Impact levels are preliminary rule-based assessments.")
    print("They are not official procurement decisions.")
    print("Suppliers must verify changes in official documents.")

    print("\nSupplier impact analysis completed!")


if __name__ == "__main__":
    main()
