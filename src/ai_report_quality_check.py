
from pathlib import Path
import json

BASE_DIR = Path(__file__).resolve().parent.parent

REPORT_FILE = (
    BASE_DIR
    / "data"
    / "processed"
    / "changes"
    / "ai_intelligence_report.json"
)

EXPECTED_TENDERS = {
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005"
}

VALID_DIRECTIONS = {
    "POSTPONED",
    "ADVANCED",
    "UNCHANGED",
    "MANUAL_REVIEW"
}

VALID_IMPACTS = {
    "HIGH",
    "MEDIUM",
    "LOW",
    "MANUAL_REVIEW"
}


def main():

    print("=" * 65)
    print("TENDER AI - AI REPORT QUALITY CHECK")
    print("=" * 65)

    if not REPORT_FILE.exists():
        print("FAILED: AI intelligence report not found.")
        return

    with open(REPORT_FILE, "r", encoding="utf-8") as file:
        reports = json.load(file)

    issues = []

    actual_ids = {
        report.get("tender_id")
        for report in reports
    }

    if len(reports) != len(EXPECTED_TENDERS):
        issues.append("Unexpected number of tender reports.")

    if actual_ids != EXPECTED_TENDERS:
        issues.append("Missing or unexpected tender IDs.")

    seen_ids = set()

    for report in reports:

        tender_id = report.get("tender_id", "UNKNOWN")

        print("\nChecking:", tender_id)

        if tender_id in seen_ids:
            issues.append(f"{tender_id}: Duplicate report.")

        seen_ids.add(tender_id)

        change = report.get("change_detection", {})
        semantic = report.get("semantic_matching", {})
        direction = report.get("change_direction", {})
        impact = report.get("supplier_impact", {})
        verification = report.get("verification", {})

        if not change.get("original_value"):
            issues.append(f"{tender_id}: Original value missing.")

        if not change.get("revised_value"):
            issues.append(f"{tender_id}: Revised value missing.")

        if change.get("change_status") != "MODIFIED":
            issues.append(f"{tender_id}: Unexpected change status.")

        if direction.get("direction") not in VALID_DIRECTIONS:
            issues.append(f"{tender_id}: Invalid direction.")

        if impact.get("impact_level") not in VALID_IMPACTS:
            issues.append(f"{tender_id}: Invalid impact level.")

        if not semantic.get("original_page"):
            issues.append(f"{tender_id}: Original page missing.")

        if not semantic.get("revised_page"):
            issues.append(f"{tender_id}: Revised page missing.")

        if verification.get("evidence_verified") is not False:
            issues.append(
                f"{tender_id}: Evidence verification status must remain unverified."
            )

        if report.get("decision_status") != "PRELIMINARY_AI_ANALYSIS":
            issues.append(f"{tender_id}: Incorrect decision status.")

        if tender_id == "TENDER_005":
            if not verification.get("additional_date_review_required"):
                issues.append(
                    "TENDER_005: Additional date warning was not preserved."
                )

        print("Change:", change.get("change_status"))
        print("Direction:", direction.get("direction"))
        print("Impact:", impact.get("impact_level"))
        print("Original page:", semantic.get("original_page"))
        print("Revised page:", semantic.get("revised_page"))

    print("\n" + "=" * 65)
    print("QUALITY CHECK SUMMARY")
    print("=" * 65)

    print("Reports checked:", len(reports))
    print("Unique tender IDs:", len(seen_ids))
    print("Issues found:", len(issues))

    if issues:
        print("\nQUALITY CHECK FAILED")

        for issue in issues:
            print("-", issue)

    else:
        print("\nQUALITY CHECK PASSED")
        print("All expected tender reports passed structural checks.")

    print("\nIMPORTANT:")
    print("This check validates report structure and consistency.")
    print("It does not prove semantic or legal correctness.")
    print("Official tender documents still require human verification.")


if __name__ == "__main__":
    main()
