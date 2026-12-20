
import json
from pathlib import Path

CHANGES_DIR = Path("data/processed/changes")
TENDER_COUNT = 5


def load_json(path):
    if not path.exists():
        return None

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def generate_recommendation(result):

    event_type = result.get("event_type")
    status = result.get("status")

    original_events = result.get("original_events", [])
    revised_events = result.get("revised_events", [])

    if event_type == "FORMAL_PREBID":

        if status == "ADVANCED":
            return {
                "supplier_impact": (
                    "Less preparation time is available "
                    "before the pre-bid meeting."
                ),
                "priority": "HIGH",
                "recommended_action": (
                    "Prepare clarification questions immediately "
                    "and attend the revised pre-bid meeting."
                )
            }

        if status == "POSTPONED":
            return {
                "supplier_impact": (
                    "The pre-bid meeting has moved to a later date."
                ),
                "priority": "MEDIUM",
                "recommended_action": (
                    "Update the meeting calendar, review tender "
                    "requirements, and prepare questions before "
                    "the revised meeting."
                )
            }

        if status == "UNCHANGED":
            return {
                "supplier_impact": (
                    "No date difference was detected."
                ),
                "priority": "LOW",
                "recommended_action": (
                    "Keep the existing pre-bid meeting schedule."
                )
            }

    if event_type in [
        "BID_SUBMISSION_END",
        "BID_OPENING"
    ]:

        if status == "NOT_MENTIONED_IN_CORRIGENDUM":
            return {
                "supplier_impact": (
                    "This event was not mentioned in the "
                    "available corrigendum text."
                ),
                "priority": "VERIFY",
                "recommended_action": (
                    "Check the latest official GeM tender page "
                    "and confirm the current event date."
                )
            }

        if status in [
            "POSTPONED",
            "ADVANCED",
            "UNCHANGED"
        ]:
            return {
                "supplier_impact": (
                    "A date comparison was detected for this "
                    "bid schedule event."
                ),
                "priority": "HIGH",
                "recommended_action": (
                    "Verify the revised schedule on the official "
                    "GeM portal and update the bid preparation plan."
                )
            }

    if event_type == "ADDITIONAL_PREBID_REFERENCE":

        if not original_events and not revised_events:
            return {
                "supplier_impact": (
                    "No additional pre-bid reference was found "
                    "in either document."
                ),
                "priority": "NOT_APPLICABLE",
                "recommended_action": (
                    "No additional-reference review is required."
                )
            }

        if original_events and not revised_events:
            return {
                "supplier_impact": (
                    "An additional pre-bid reference exists in "
                    "the original document but has no directly "
                    "matched reference in the corrigendum."
                ),
                "priority": "MANUAL_REVIEW",
                "recommended_action": (
                    "Compare the original pre-bid note with the "
                    "corrigendum and confirm whether the meeting "
                    "arrangement was replaced."
                )
            }

        return {
            "supplier_impact": (
                "An additional pre-bid reference requires "
                "further comparison."
            ),
            "priority": "MANUAL_REVIEW",
            "recommended_action": (
                "Manually verify the additional pre-bid "
                "reference against both documents."
            )
        }

    return {
        "supplier_impact": (
            "Impact could not be determined automatically."
        ),
        "priority": "MANUAL_REVIEW",
        "recommended_action": (
            "Review the original tender and corrigendum manually."
        )
    }


for number in range(1, TENDER_COUNT + 1):

    tender_id = f"TENDER_{number:03d}"

    report_path = CHANGES_DIR / (
        f"{tender_id}_date_change_report.json"
    )

    report = load_json(report_path)

    if report is None:
        print("\nMissing report:", tender_id)
        continue

    recommendations = []

    for result in report.get("results", []):

        recommendation = generate_recommendation(result)

        recommendations.append({
            "event_type": result.get("event_type"),
            "status": result.get("status"),
            "original_date": result.get("original_date"),
            "revised_date": result.get("revised_date"),
            "original_page": result.get("original_page"),
            "revised_page": result.get("revised_page"),
            **recommendation
        })

    output = {
        "tender_id": tender_id,
        "analysis_type": (
            "RULE_BASED_SUPPLIER_ACTION_RECOMMENDATION"
        ),
        "notice": (
            "Recommendations are preliminary and must be "
            "verified against official tender documents."
        ),
        "total_recommendations": len(recommendations),
        "recommendations": recommendations
    }

    output_path = CHANGES_DIR / (
        f"{tender_id}_supplier_actions.json"
    )

    output_path.write_text(
        json.dumps(output, indent=4),
        encoding="utf-8"
    )

    print("\n" + "=" * 55)
    print("TENDER:", tender_id)
    print("=" * 55)

    for item in recommendations:
        print("\nEvent:", item["event_type"])
        print("Status:", item["status"])
        print("Priority:", item["priority"])
        print("Supplier impact:", item["supplier_impact"])
        print("Recommended action:", item["recommended_action"])

    print("\nSaved:", output_path)


print("\nSupplier recommendation generation completed.")
