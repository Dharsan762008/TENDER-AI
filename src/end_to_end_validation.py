
import json
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent

REQUIRED_FILES = [
    "data/processed/original",
    "data/processed/revised",
    "data/processed/clauses",
    "data/processed/requirements",
    "data/processed/changes",
    "data/processed/changes/all_tenders_supplier_impact_report.json",
    "data/processed/changes/all_tenders_supplier_impact.csv",
    "data/processed/changes/final_report_quality_check.json",
    "data/processed/changes/project_executive_summary.json",
    "data/processed/changes/project_tender_summary.csv"
]

EXPECTED_TENDERS = [
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005"
]


def check_path(relative_path):
    path = BASE_DIR / relative_path
    return path.exists()


def check_folder_has_files(relative_path):
    path = BASE_DIR / relative_path

    if not path.exists() or not path.is_dir():
        return False

    return any(path.iterdir())


def validate_executive_summary():
    path = (
        BASE_DIR
        / "data"
        / "processed"
        / "changes"
        / "project_executive_summary.json"
    )

    with open(path, "r", encoding="utf-8") as file:
        data = json.load(file)

    statistics = data.get("overall_statistics", {})

    checks = {
        "5 tenders processed":
            statistics.get("tenders_processed") == 5,

        "20 recommendations":
            statistics.get("total_recommendations") == 20,

        "1 high priority":
            statistics.get("high_priority") == 1,

        "10 verify recommendations":
            statistics.get("verify_required") == 10,

        "4 postponed changes":
            statistics.get("postponed_changes") == 4,

        "1 advanced change":
            statistics.get("advanced_changes") == 1,

        "15 not mentioned":
            statistics.get("not_mentioned_in_corrigendum") == 15,

        "Quality validation passed":
            data.get("quality_validation", {}).get("status") == "PASSED"
    }

    return checks


def main():
    print("=" * 65)
    print("TENDER AI — END-TO-END VALIDATION")
    print("=" * 65)

    results = []

    print("\n1. REQUIRED OUTPUT CHECK")
    print("-" * 65)

    for item in REQUIRED_FILES:
        path = BASE_DIR / item

        if item.endswith("original") or item.endswith("revised") \
                or item.endswith("clauses") or item.endswith("requirements") \
                or item.endswith("changes"):
            passed = check_folder_has_files(item)
        else:
            passed = check_path(item)

        results.append(passed)

        print(
            f"{'PASSED' if passed else 'FAILED'} | {item}"
        )

    print("\n2. TENDER DATA CHECK")
    print("-" * 65)

    original_folder = BASE_DIR / "data" / "processed" / "original"
    revised_folder = BASE_DIR / "data" / "processed" / "revised"

    for tender_id in EXPECTED_TENDERS:
        original_file = original_folder / f"{tender_id}_original.txt"
        revised_file = revised_folder / f"{tender_id}_revised.txt"

        passed = original_file.exists() and revised_file.exists()
        results.append(passed)

        print(
            f"{'PASSED' if passed else 'FAILED'} | "
            f"{tender_id} original/revised text"
        )

    print("\n3. EXECUTIVE SUMMARY CHECK")
    print("-" * 65)

    summary_checks = validate_executive_summary()

    for label, passed in summary_checks.items():
        results.append(passed)

        print(
            f"{'PASSED' if passed else 'FAILED'} | {label}"
        )

    passed_count = sum(results)
    total_count = len(results)
    failed_count = total_count - passed_count

    overall_status = (
        "PASSED" if failed_count == 0 else "FAILED"
    )

    print("\n" + "=" * 65)
    print("FINAL VALIDATION RESULT")
    print("=" * 65)

    print(f"Checks passed: {passed_count}/{total_count}")
    print(f"Checks failed: {failed_count}")
    print(f"Overall status: {overall_status}")

    report = {
        "project": "TENDER AI",
        "validation_type": "End-to-End Project Validation",
        "checks_passed": passed_count,
        "checks_failed": failed_count,
        "total_checks": total_count,
        "status": overall_status
    }

    output = (
        BASE_DIR
        / "data"
        / "processed"
        / "changes"
        / "end_to_end_validation.json"
    )

    with open(output, "w", encoding="utf-8") as file:
        json.dump(report, file, indent=4)

    print(f"\nSaved: {output.name}")


if __name__ == "__main__":
    main()
