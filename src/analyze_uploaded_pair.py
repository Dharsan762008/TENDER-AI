from __future__ import annotations

import argparse
from collections import Counter
import csv
from io import StringIO
import json
from pathlib import Path
import sys
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = BASE_DIR / "src"
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from src import user_workspace


# ============================================================
# SAVE JSON / CSV (STRICTLY BOUND TO EXPLICIT output_dir)
# ============================================================

def save_json(
    filename: str,
    records: Any,
    output_dir: Path,
) -> Path:
    """Atomically save JSON strictly within the supplied user output_dir."""
    if output_dir is None:
        raise ValueError("Explicit user output directory is required.")

    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = user_workspace.resolve_path_within(
        output_dir, filename, must_exist=False
    )
    if output_file.suffix.lower() != ".json":
        raise ValueError(f"Expected a .json filename, got: {output_file.name}")

    user_workspace.atomic_write_json(
        output_file,
        records,
        allowed_dir=output_dir,
    )
    print("Saved:", output_file.name)
    return output_file


def save_csv(
    filename: str,
    records: list[dict[str, Any]],
    output_dir: Path,
) -> Path | None:
    """Atomically save CSV strictly within the supplied user output_dir."""
    if output_dir is None:
        raise ValueError("Explicit user output directory is required.")

    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = user_workspace.resolve_path_within(
        output_dir, filename, must_exist=False
    )
    if output_file.suffix.lower() != ".csv":
        raise ValueError(f"Expected a .csv filename, got: {output_file.name}")

    if not records:
        print(f"No records available for {output_file.name}")
        return None

    fields = list(
        dict.fromkeys(
            key for record in records for key in record.keys()
        )
    )

    buffer = StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=fields,
        extrasaction="ignore",
    )
    writer.writeheader()

    for record in records:
        row = {}
        for key, value in record.items():
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            row[key] = value
        writer.writerow(row)

    # UTF-8 with BOM to preserve existing Excel-compatible CSV format.
    user_workspace.atomic_write_bytes(
        output_file,
        buffer.getvalue().encode("utf-8-sig"),
        allowed_dir=output_dir,
    )
    print("Saved:", output_file.name)
    return output_file


# ============================================================
# MAIN AI PIPELINE
# ============================================================

def main(user_id: str | None = None) -> bool:
    if not user_id:
        raise ValueError("Authenticated user ID is required.")

    uid = user_workspace.validate_user_id(user_id)

    # Lazy imports keep lightweight module validation fast and isolate errors.
    from sentence_transformers import SentenceTransformer
    from semantic_clause_matcher import (
        MODEL_NAME,
        load_clauses,
        match_document,
    )
    from advanced_clause_comparator import compare_documents
    from field_value_comparator import classify_record
    from change_direction_analyzer import analyze_direction
    from supplier_impact_analyzer import analyze_supplier_impact

    with user_workspace.workspace_lock(uid, "processing"):
        workspace = user_workspace.initialize_user_workspace(uid)

        clause_dir = workspace["clause_dir"]
        output_dir = workspace["analysis_dir"]

        original_file = user_workspace.resolve_path_within(
            clause_dir, "original_tender_clauses.json", must_exist=False
        )
        revised_file = user_workspace.resolve_path_within(
            clause_dir, "revised_corrigendum_clauses.json", must_exist=False
        )

        print("=" * 70)
        print("TENDER AI - UPLOADED TENDER INTELLIGENCE PIPELINE")
        print("=" * 70)

        output_dir.mkdir(parents=True, exist_ok=True)

        # --------------------------------------------------------
        # STEP 1: CHECK INPUT FILES
        # --------------------------------------------------------

        try:
            original_file = user_workspace.resolve_path_within(
                clause_dir, "original_tender_clauses.json", must_exist=True
            )
            revised_file = user_workspace.resolve_path_within(
                clause_dir, "revised_corrigendum_clauses.json", must_exist=True
            )
        except (FileNotFoundError, ValueError) as error:
            print(f"ERROR: {error}")
            return False

        original_clauses = load_clauses(original_file)
        revised_clauses = load_clauses(revised_file)

        if not original_clauses or not revised_clauses:
            print("ERROR: One or both documents contain no clauses.")
            return False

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
            revised_clauses,
        )

        save_json("advanced_clause_comparison.json", advanced_results, output_dir)
        save_csv("advanced_clause_comparison.csv", advanced_results, output_dir)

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
            revised_clauses,
        )

        save_json("semantic_matches.json", semantic_results, output_dir)
        save_csv("semantic_matches.csv", semantic_results, output_dir)

        print("Semantic matches:", len(semantic_results))

        if not semantic_results:
            print("\nNo matching paragraphs were generated.")
            print("Manual document inspection is required.")
            return False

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

        save_json("field_comparison.json", field_results, output_dir)
        save_csv("field_comparison.csv", field_results, output_dir)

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

        save_json("change_direction.json", direction_results, output_dir)
        save_csv("change_direction.csv", direction_results, output_dir)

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

        save_json("supplier_impact.json", impact_results, output_dir)
        save_csv("supplier_impact.csv", impact_results, output_dir)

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
                "records": advanced_results,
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
            ),
        }

        save_json("uploaded_tender_report.json", combined_report, output_dir)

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
        print("\nEvidence verified: NO")
        print("Decision status: PRELIMINARY ANALYSIS")
        print("\nUploaded tender AI pipeline completed!")

        return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", default=None)
    args = parser.parse_args()

    verified = user_workspace.verify_registered_user(args.user_id)
    ok = main(user_id=verified["id"])
    sys.exit(0 if ok else 1)
