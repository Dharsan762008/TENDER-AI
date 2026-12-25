
from pathlib import Path
import json
import csv
import sys
from collections import Counter

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "src"))

from sentence_transformers import SentenceTransformer

from semantic_clause_matcher import (
    MODEL_NAME,
    load_clauses,
    match_document
)

from advanced_clause_comparator import compare_documents

from field_value_comparator import classify_record
from change_direction_analyzer import analyze_direction
from supplier_impact_analyzer import analyze_supplier_impact
from user_workspace import get_user_workspace
import argparse


# ============================================================
# PROJECT PATHS
# ============================================================

UPLOAD_DIR = BASE_DIR / "data" / "processed" / "uploads"
CLAUSE_DIR = UPLOAD_DIR / "clauses"

ORIGINAL_FILE = CLAUSE_DIR / "original_tender_clauses.json"
REVISED_FILE = CLAUSE_DIR / "revised_corrigendum_clauses.json"

OUTPUT_DIR = UPLOAD_DIR / "analysis"


# ============================================================
# SAVE JSON
# ============================================================

def save_json(filename, records):

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_file = OUTPUT_DIR / filename

    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(records, file, indent=4, ensure_ascii=False)

    print("Saved:", output_file)


# ============================================================
# SAVE CSV - SUPPORT DIFFERENT RECORD FIELDS
# ============================================================

def save_csv(filename, records):

    if not records:
        print(f"No records available for {filename}")
        return

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_file = OUTPUT_DIR / filename

    fields = list(dict.fromkeys(
        key
        for record in records
        for key in record.keys()
    ))

    with open(
        output_file,
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=fields,
            extrasaction="ignore"
        )

        writer.writeheader()

        for record in records:

            row = {}

            for key, value in record.items():

                if isinstance(value, (list, dict)):
                    value = json.dumps(
                        value,
                        ensure_ascii=False
                    )

                row[key] = value

            writer.writerow(row)

    print("Saved:", output_file)


# ============================================================
# MAIN AI PIPELINE
# ============================================================

def main(user_id=None):

    global UPLOAD_DIR, CLAUSE_DIR
    global ORIGINAL_FILE, REVISED_FILE, OUTPUT_DIR

    if user_id:
        workspace = get_user_workspace(user_id)

        UPLOAD_DIR = workspace["processed_dir"]
        CLAUSE_DIR = workspace["clause_dir"]

        ORIGINAL_FILE = CLAUSE_DIR / "original_tender_clauses.json"
        REVISED_FILE = CLAUSE_DIR / "revised_corrigendum_clauses.json"

        OUTPUT_DIR = workspace["analysis_dir"]

    print("=" * 70)
    print("TENDER AI - UPLOADED TENDER INTELLIGENCE PIPELINE")
    print("=" * 70)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # --------------------------------------------------------
    # STEP 1: CHECK INPUT FILES
    # --------------------------------------------------------

    if not ORIGINAL_FILE.exists():
        print("ERROR: Original clause JSON not found.")
        return

    if not REVISED_FILE.exists():
        print("ERROR: Revised clause JSON not found.")
        return

    original_clauses = load_clauses(ORIGINAL_FILE)
    revised_clauses = load_clauses(REVISED_FILE)

    if not original_clauses or not revised_clauses:
        print("ERROR: One or both documents contain no clauses.")
        return

    print("\nOriginal paragraphs:", len(original_clauses))
    print("Revised paragraphs:", len(revised_clauses))

    # --------------------------------------------------------
    # STEP 2: LOAD SEMANTIC MODEL
    # --------------------------------------------------------

    print("\nLoading multilingual semantic model...")

    model = SentenceTransformer(MODEL_NAME)

    print("Model loaded successfully.")

    # --------------------------------------------------------
    # STEP 3: ADVANCED TENDER COMPARISON
    # --------------------------------------------------------

    print("\n" + "-" * 60)
    print("STEP 1 - ADVANCED TENDER COMPARISON")
    print("-" * 60)

    advanced_results = compare_documents(
        model,
        original_clauses,
        revised_clauses
    )

    save_json(
        "advanced_clause_comparison.json",
        advanced_results
    )

    save_csv(
        "advanced_clause_comparison.csv",
        advanced_results
    )

    comparison_counts = Counter(
        record.get("change_status", "UNKNOWN")
        for record in advanced_results
    )

    print("\nAdvanced comparison summary:")

    for status, count in sorted(comparison_counts.items()):
        print(f"{status}: {count}")

    # --------------------------------------------------------
    # STEP 4: SEMANTIC CLAUSE MATCHING
    # --------------------------------------------------------

    print("\n" + "-" * 60)
    print("STEP 2 - SEMANTIC CLAUSE MATCHING")
    print("-" * 60)

    semantic_results = match_document(
        model,
        "UPLOADED_TENDER",
        original_clauses,
        revised_clauses
    )

    save_json(
        "semantic_matches.json",
        semantic_results
    )

    save_csv(
        "semantic_matches.csv",
        semantic_results
    )

    print("Semantic matches:", len(semantic_results))

    if not semantic_results:
        print("\nNo matching paragraphs were generated.")
        print("Manual document inspection is required.")
        return

    # --------------------------------------------------------
    # STEP 5: PRE-BID DATE VALUE COMPARISON
    # --------------------------------------------------------

    print("\n" + "-" * 60)
    print("STEP 3 - PRE-BID DATE VALUE COMPARISON")
    print("-" * 60)

    date_matches = []

    for record in semantic_results:

        matched_fields = record.get("matched_fields", [])

        if (
            "PRE_BID_DATE" in matched_fields
            and record.get("original_primary_date")
            and record.get("revised_primary_date")
        ):
            date_matches.append(record)

    field_results = []

    for record in date_matches:

        result = classify_record(record)
        field_results.append(result)

        print("\nOriginal:", result["original_value"])
        print("Revised:", result["revised_value"])
        print("Comparison:", result["value_comparison"])
        print("Status:", result["change_status"])

    save_json("field_comparison.json", field_results)
    save_csv("field_comparison.csv", field_results)

    # --------------------------------------------------------
    # STEP 6: CHANGE DIRECTION
    # --------------------------------------------------------

    print("\n" + "-" * 60)
    print("STEP 4 - CHANGE DIRECTION ANALYSIS")
    print("-" * 60)

    direction_results = []

    for record in field_results:

        result = analyze_direction(record)
        direction_results.append(result)

        print("\nDirection:", result["direction"])
        print("Difference hours:", result["difference_hours"])

    save_json("change_direction.json", direction_results)
    save_csv("change_direction.csv", direction_results)

    # --------------------------------------------------------
    # STEP 7: SUPPLIER IMPACT
    # --------------------------------------------------------

    print("\n" + "-" * 60)
    print("STEP 5 - SUPPLIER IMPACT ANALYSIS")
    print("-" * 60)

    impact_results = []

    for record in direction_results:

        result = analyze_supplier_impact(record)
        impact_results.append(result)

        print("\nImpact:", result["impact_level"])
        print("Recommendation:", result["recommended_action"])

    save_json("supplier_impact.json", impact_results)
    save_csv("supplier_impact.csv", impact_results)

    # --------------------------------------------------------
    # STEP 8: COMBINED REPORT
    # --------------------------------------------------------

    combined_report = {

        "tender_id": "UPLOADED_TENDER",

        "processing_status": "COMPLETED",

        "original_paragraphs": len(original_clauses),

        "revised_paragraphs": len(revised_clauses),

        "advanced_comparison": {
            "total_records": len(advanced_results),
            "status_summary": dict(comparison_counts),
            "records": advanced_results
        },

        "semantic_matches": len(semantic_results),

        "prebid_date_comparisons": len(field_results),

        "date_comparisons": field_results,

        "change_direction": direction_results,

        "supplier_impact": impact_results,

        "unmatched_or_unverified_date_matches": (
            len(semantic_results) - len(field_results)
        ),

        "evidence_verified": False,

        "decision_status": "PRELIMINARY_ANALYSIS",

        "notice": (
            "AI-generated results require manual verification "
            "against the original tender and official corrigendum. "
            "Absence from a corrigendum does not establish deletion. "
            "All detected changes require human review."
        )
    }

    save_json(
        "uploaded_tender_report.json",
        combined_report
    )

    # --------------------------------------------------------
    # STEP 9: FINAL SUMMARY
    # --------------------------------------------------------

    print("\n" + "=" * 70)
    print("UPLOADED TENDER AI PIPELINE SUMMARY")
    print("=" * 70)

    print("Original paragraphs:", len(original_clauses))
    print("Revised paragraphs:", len(revised_clauses))

    print("Advanced comparison records:", len(advanced_results))

    for status, count in sorted(comparison_counts.items()):
        print(f"{status}: {count}")

    print("Semantic matches:", len(semantic_results))
    print("Date comparisons:", len(field_results))
    print("Supplier impact records:", len(impact_results))

    print("\nOutput folder:")
    print(OUTPUT_DIR)

    print("\nEvidence verified: NO")
    print("Decision status: PRELIMINARY ANALYSIS")

    print("\nUploaded tender AI pipeline completed!")


if __name__ == "__main__":

    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", default=None)

    args = parser.parse_args()

    main(user_id=args.user_id)
