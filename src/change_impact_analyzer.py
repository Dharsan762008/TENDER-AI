
import json
from pathlib import Path

CHANGE_DIR = Path("data/processed/changes")


def analyze_prebid_impact(comparison):
    status = comparison.get("status", "UNKNOWN")

    if status == "POSTPONED":
        days = comparison.get("difference", {}).get("days", 0)
        hours = comparison.get("difference", {}).get("hours", 0)
        minutes = comparison.get("difference", {}).get("minutes", 0)

        return {
            "category": "DEADLINE",
            "change_type": "PRE_BID_POSTPONED",
            "impact_level": "MEDIUM",
            "impact": (
                "The pre-bid meeting has been postponed. "
                "Suppliers may receive additional preparation time."
            ),
            "recommended_action": (
                "Verify the revised meeting date and time. "
                "Update the bid preparation schedule and attend the meeting."
            ),
            "time_difference": {
                "days": days,
                "hours": hours,
                "minutes": minutes
            }
        }

    elif status == "ADVANCED":
        return {
            "category": "DEADLINE",
            "change_type": "PRE_BID_ADVANCED",
            "impact_level": "HIGH",
            "impact": (
                "The pre-bid meeting has been moved earlier. "
                "Suppliers may have less time to prepare questions."
            ),
            "recommended_action": (
                "Check the revised meeting time immediately. "
                "Prepare questions and update the bid preparation schedule."
            ),
            "time_difference": comparison.get("difference", {})
        }

    elif status == "UNCHANGED":
        return {
            "category": "DEADLINE",
            "change_type": "NO_CHANGE",
            "impact_level": "LOW",
            "impact": "No pre-bid date or time change was detected.",
            "recommended_action": "Continue following the existing schedule."
        }

    return {
        "category": "DEADLINE",
        "change_type": "REQUIRES_REVIEW",
        "impact_level": "UNKNOWN",
        "impact": "The pre-bid change could not be classified automatically.",
        "recommended_action": "Manually compare the original and revised documents."
    }


def create_impact_report(path):
    with open(path, "r", encoding="utf-8") as file:
        report = json.load(file)

    comparison = report.get("prebid_change", {}).get(
        "comparison", {}
    )

    impact = analyze_prebid_impact(comparison)

    deadline_impacts = []

    for field, details in report.get("deadline_changes", {}).items():
        deadline_impacts.append({
            "field": field,
            "status": details.get("status"),
            "impact_level": "NOT_ASSESSED",
            "reason": (
                "The field was not mentioned in the corrigendum. "
                "No conclusion about whether it changed can be made."
            )
        })

    output = {
        "tender_id": report.get("tender_id"),
        "analysis_type": "INITIAL_RULE_BASED_IMPACT_ANALYSIS",
        "prebid_impact": impact,
        "deadline_impacts": deadline_impacts,
        "validation_warning": (
            "This is an initial rule-based assessment. "
            "Verify every detected change against the source PDF "
            "before making a bidding decision."
        )
    }

    output_path = path.parent / (
        report["tender_id"] + "_impact_analysis.json"
    )

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(output, file, indent=4, ensure_ascii=False)

    print(f"\nTender: {report['tender_id']}")
    print("Category:", impact["category"])
    print("Change:", impact["change_type"])
    print("Impact level:", impact["impact_level"])
    print("Impact:", impact["impact"])
    print("Saved:", output_path)


def main():
    files = sorted(
        CHANGE_DIR.glob("*_combined_change_report.json")
    )

    if not files:
        print("No combined reports found.")
        return

    for path in files:
        create_impact_report(path)

    print("\nImpact analysis completed.")
    print("Reports created:", len(files))


if __name__ == "__main__":
    main()
