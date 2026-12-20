
from pathlib import Path
import json
import csv

BASE_DIR = Path(__file__).resolve().parent.parent

CHANGE_DIR = BASE_DIR / "data" / "processed" / "changes"

INPUT_FILES = {
    "semantic": CHANGE_DIR / "semantic_clause_matches.json",
    "comparison": CHANGE_DIR / "field_value_comparison.json",
    "direction": CHANGE_DIR / "change_direction_analysis.json",
    "impact": CHANGE_DIR / "supplier_impact_analysis.json",
    "evaluation": CHANGE_DIR / "date_change_evaluation.json"
}

OUTPUT_JSON = CHANGE_DIR / "ai_intelligence_report.json"
OUTPUT_CSV = CHANGE_DIR / "ai_intelligence_report.csv"


def load_json(path):
    if not path.exists():
        raise FileNotFoundError(f"Required file missing: {path}")

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def index_by_tender(records):
    indexed = {}

    for record in records:
        tender_id = record.get("tender_id")

        if tender_id:
            indexed[tender_id] = record

    return indexed


def build_report(semantic, comparison, direction, impact, evaluation):

    tender_id = comparison.get("tender_id")

    semantic_fields = semantic.get("revised_fields", [])
    original_fields = semantic.get("best_original_fields", [])

    if not original_fields:
        original_fields = semantic.get("best_original_source_category")

    evaluation_status = evaluation.get("evaluation", "NOT_EVALUATED")

    return {
        "tender_id": tender_id,

        "change_detection": {
            "field": comparison.get("field"),
            "original_value": comparison.get("original_value"),
            "revised_value": comparison.get("revised_value"),
            "comparison": comparison.get("value_comparison"),
            "change_status": comparison.get("change_status")
        },

        "semantic_matching": {
            "revised_category": semantic.get("revised_category"),
            "original_category": semantic.get("best_original_category"),
            "revised_fields": semantic_fields,
            "original_fields": original_fields,
            "original_page": semantic.get("best_original_page"),
            "revised_page": semantic.get("revised_page"),
            "manual_verification_required": semantic.get(
                "manual_verification_required", True
            )
        },

        "change_direction": {
            "direction": direction.get("direction"),
            "difference_hours": direction.get("difference_hours")
        },

        "supplier_impact": {
            "impact_level": impact.get("impact_level"),
            "explanation": impact.get("supplier_impact"),
            "recommended_action": impact.get("recommended_action")
        },

        "verification": {
            "additional_date_review_required": comparison.get(
                "additional_date_review_required", False
            ),
            "review_status": comparison.get("review_status"),
            "evidence_verified": False,
            "evaluation_result": evaluation_status
        },

        "decision_status": "PRELIMINARY_AI_ANALYSIS"
    }


def main():

    print("=" * 70)
    print("TENDER AI - AI INTELLIGENCE INTEGRATOR")
    print("=" * 70)

    data = {}

    try:
        for name, path in INPUT_FILES.items():
            data[name] = load_json(path)

    except FileNotFoundError as error:
        print("\nERROR:", error)
        print("\nRun the required previous modules first.")
        return

    semantic_index = index_by_tender(data["semantic"])
    comparison_index = index_by_tender(data["comparison"])
    direction_index = index_by_tender(data["direction"])
    impact_index = index_by_tender(data["impact"])

    evaluation_data = data["evaluation"]
    evaluation_index = index_by_tender(
        evaluation_data.get("results", [])
    )

    tender_ids = sorted(comparison_index.keys())

    reports = []

    for tender_id in tender_ids:

        if tender_id not in semantic_index:
            print("WARNING: Semantic record missing:", tender_id)
            continue

        if tender_id not in direction_index:
            print("WARNING: Direction record missing:", tender_id)
            continue

        if tender_id not in impact_index:
            print("WARNING: Impact record missing:", tender_id)
            continue

        report = build_report(
            semantic_index[tender_id],
            comparison_index[tender_id],
            direction_index[tender_id],
            impact_index[tender_id],
            evaluation_index.get(tender_id, {})
        )

        reports.append(report)

        print("\n" + "-" * 60)
        print("Tender:", tender_id)
        print(
            "Change:",
            report["change_detection"]["change_status"]
        )
        print(
            "Direction:",
            report["change_direction"]["direction"]
        )
        print(
            "Impact:",
            report["supplier_impact"]["impact_level"]
        )
        print(
            "Evaluation:",
            report["verification"]["evaluation_result"]
        )

    CHANGE_DIR.mkdir(parents=True, exist_ok=True)

    with open(OUTPUT_JSON, "w", encoding="utf-8") as file:
        json.dump(reports, file, indent=4, ensure_ascii=False)

    csv_rows = []

    for report in reports:
        row = {
            "tender_id": report["tender_id"],
            "change_field": report["change_detection"]["field"],
            "original_value": report["change_detection"]["original_value"],
            "revised_value": report["change_detection"]["revised_value"],
            "change_status": report["change_detection"]["change_status"],
            "direction": report["change_direction"]["direction"],
            "difference_hours": report["change_direction"]["difference_hours"],
            "impact_level": report["supplier_impact"]["impact_level"],
            "recommended_action": report["supplier_impact"]["recommended_action"],
            "original_page": report["semantic_matching"]["original_page"],
            "revised_page": report["semantic_matching"]["revised_page"],
            "additional_date_review": report["verification"]["additional_date_review_required"],
            "evaluation": report["verification"]["evaluation_result"],
            "decision_status": report["decision_status"]
        }

        csv_rows.append(row)

    if csv_rows:
        with open(
            OUTPUT_CSV,
            "w",
            newline="",
            encoding="utf-8-sig"
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=list(csv_rows[0].keys())
            )

            writer.writeheader()
            writer.writerows(csv_rows)

    print("\n" + "=" * 70)
    print("AI INTELLIGENCE INTEGRATION SUMMARY")
    print("=" * 70)

    print("Tenders processed:", len(reports))
    print("Semantic matches:", len(semantic_index))
    print("Date comparisons:", len(comparison_index))
    print("Direction analyses:", len(direction_index))
    print("Supplier impact reports:", len(impact_index))
    print("Evaluation records:", len(evaluation_index))

    print("\nJSON:", OUTPUT_JSON)
    print("CSV:", OUTPUT_CSV)

    print("\nIMPORTANT:")
    print("This report combines semantic matching and rule-based analysis.")
    print("Evaluation covers only manually annotated Deadline records.")
    print("Evidence and procurement decisions still require human verification.")

    print("\nAI intelligence integration completed!")


if __name__ == "__main__":
    main()
