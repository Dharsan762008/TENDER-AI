
from pathlib import Path
import json
import csv
import sys
from collections import Counter

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "src"))

from sentence_transformers import SentenceTransformer

from advanced_clause_comparator import (
    MODEL_NAME,
    compare_documents
)

from semantic_clause_matcher import load_clauses


CLAUSE_DIR = BASE_DIR / "data" / "processed" / "clauses"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "advanced_comparison"

TENDER_IDS = [
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005"
]


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False)


def save_csv(path, records):
    if not records:
        return

    fieldnames = sorted({
        key
        for record in records
        for key in record.keys()
    })

    with open(path, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames,
            extrasaction="ignore"
        )
        writer.writeheader()

        for record in records:
            row = {
                key: (
                    json.dumps(value, ensure_ascii=False)
                    if isinstance(value, (dict, list))
                    else value
                )
                for key, value in record.items()
            }
            writer.writerow(row)


def main():
    print("=" * 75)
    print("TENDER AI - FIVE TENDER ADVANCED COMPARISON VALIDATION")
    print("=" * 75)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Verify all input files before loading the model.
    for tender_id in TENDER_IDS:
        original_file = (
            CLAUSE_DIR / f"{tender_id}_original_clauses.json"
        )
        revised_file = (
            CLAUSE_DIR / f"{tender_id}_revised_clauses.json"
        )

        if not original_file.exists() or not revised_file.exists():
            print(f"ERROR: Missing clause files for {tender_id}")
            return

    print("\nAll five tender pairs found.")
    print("\nLoading multilingual semantic model...")

    model = SentenceTransformer(MODEL_NAME)

    print("Model loaded successfully.")

    summary = []

    for tender_id in TENDER_IDS:
        print("\n" + "-" * 75)
        print(f"PROCESSING: {tender_id}")
        print("-" * 75)

        original_file = (
            CLAUSE_DIR / f"{tender_id}_original_clauses.json"
        )
        revised_file = (
            CLAUSE_DIR / f"{tender_id}_revised_clauses.json"
        )

        try:
            original_clauses = load_clauses(original_file)
            revised_clauses = load_clauses(revised_file)

            if not original_clauses or not revised_clauses:
                raise ValueError("Original or revised clause file is empty.")

            print("Original paragraphs:", len(original_clauses))
            print("Revised paragraphs:", len(revised_clauses))

            results = compare_documents(
                model,
                original_clauses,
                revised_clauses
            )

            counts = Counter(
                record.get("change_status", "UNKNOWN")
                for record in results
            )

            json_path = OUTPUT_DIR / (
                f"{tender_id}_comparison.json"
            )
            csv_path = OUTPUT_DIR / (
                f"{tender_id}_comparison.csv"
            )

            save_json(json_path, results)
            save_csv(csv_path, results)

            print("\nComparison records:", len(results))

            for status, count in sorted(counts.items()):
                print(f"{status}: {count}")

            print("JSON report:", json_path.name)
            print("CSV report:", csv_path.name)
            print("Evidence verified: NO")
            print("Manual verification required: YES")

            summary.append({
                "tender_id": tender_id,
                "status": "SUCCESS",
                "original_paragraphs": len(original_clauses),
                "revised_paragraphs": len(revised_clauses),
                "comparison_records": len(results),
                "status_counts": dict(counts),
                "error": ""
            })

        except Exception as error:
            print(f"ERROR processing {tender_id}: {error}")

            summary.append({
                "tender_id": tender_id,
                "status": "FAILED",
                "original_paragraphs": 0,
                "revised_paragraphs": 0,
                "comparison_records": 0,
                "status_counts": {},
                "error": str(error)
            })

    # Save combined validation summary.
    save_json(
        OUTPUT_DIR / "five_tender_validation_summary.json",
        summary
    )

    summary_csv = []

    for item in summary:
        summary_csv.append({
            "tender_id": item["tender_id"],
            "status": item["status"],
            "original_paragraphs": item["original_paragraphs"],
            "revised_paragraphs": item["revised_paragraphs"],
            "comparison_records": item["comparison_records"],
            "status_counts": json.dumps(
                item["status_counts"],
                ensure_ascii=False
            ),
            "error": item["error"]
        })

    save_csv(
        OUTPUT_DIR / "five_tender_validation_summary.csv",
        summary_csv
    )

    successful = sum(
        item["status"] == "SUCCESS"
        for item in summary
    )

    failed = len(summary) - successful

    print("\n" + "=" * 75)
    print("FIVE TENDER VALIDATION SUMMARY")
    print("=" * 75)

    print(f"Total tenders: {len(TENDER_IDS)}")
    print(f"Successful: {successful}")
    print(f"Failed: {failed}")

    print("\nOutput folder:")
    print(OUTPUT_DIR)

    print("\nImportant:")
    print("Comparison results are AI-generated suggestions.")
    print("All classifications and evidence require manual verification.")

    if failed:
        print("\nSome tender pairs need troubleshooting.")
    else:
        print("\nAll five tender pairs processed successfully.")


if __name__ == "__main__":
    main()
