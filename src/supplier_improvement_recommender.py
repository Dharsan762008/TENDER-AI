
def generate_supplier_improvements(evaluation):
    """Generate improvement recommendations from Supplier Digital Twin results."""

    recommendations = []

    category_actions = {
        "turnover": (
            "Review annual turnover requirements and provide verified "
            "financial statements or audited turnover certificates."
        ),
        "experience": (
            "Collect work orders, completion certificates and evidence "
            "of similar completed projects."
        ),
        "certificates": (
            "Upload the required valid certificates and verify their "
            "authenticity and expiry dates."
        ),
        "documents": (
            "Review the tender document checklist and upload the "
            "missing supporting documents."
        ),
        "eligibility": (
            "Verify applicable MSE, Startup or DPIIT registrations "
            "and provide supporting registration evidence."
        ),
        "land_border": (
            "Review the applicable land-border compliance conditions "
            "and provide the required declaration."
        ),
        "emd": (
            "Review the EMD amount and confirm payment capability "
            "or applicable exemption with supporting evidence."
        ),
        "quantity": (
            "Review the required supply quantity and provide evidence "
            "of available production, inventory or delivery capacity."
        ),
        "delivery": (
            "Review the delivery schedule and provide evidence of "
            "logistics and operational capacity."
        ),
        "warranty": (
            "Confirm the required warranty period and provide evidence "
            "of warranty support capability."
        ),
        "technical": (
            "Review the technical specifications and provide product "
            "datasheets, compliance details and capability evidence."
        )
    }

    for category, items in evaluation.get("category_results", {}).items():

        for item in items:

            status = item.get("status")
            if category == "technical" and status == "INSUFFICIENT_DATA":
                continue

            if status == "MATCH":
                if item.get("evidence_verification_status") != "PENDING":
                    continue

            elif status not in ["GAP", "INSUFFICIENT_DATA"]:
                continue

            if status == "GAP":
                priority = "HIGH"
                action_type = "CAPABILITY_GAP"
            elif status == "MATCH":
                priority = "VERIFY"
                action_type = "EVIDENCE_VERIFICATION"
            else:
                priority = "VERIFY"
                action_type = "MISSING_INFORMATION"

            recommendations.append({
                "category": category,
                "requirement": item.get("requirement", item.get("value", "Not specified")),
                "status": status,
                "action_type": action_type,
                "priority": priority,
                "recommended_action": category_actions.get(
                    category,
                    "Review the tender requirement and provide "
                    "supporting information."
                ),
                "data_source": item.get(
                    "data_source", "SUPPLIER_DECLARED"
                ),
                "evidence_verification_status": item.get(
                    "evidence_verification_status", "PENDING"
                ),
                "source_page": item.get("source_page")
            })

    return {
        "tender_id": evaluation.get("tender_id", "UNKNOWN"),
        "total_recommendations": len(recommendations),
        "high_priority": sum(
            item["priority"] == "HIGH" for item in recommendations
        ),
        "verification_required": sum(
            item["priority"] == "VERIFY" for item in recommendations
        ),
        "recommendations": recommendations,
        "notice": (
            "Recommendations are preliminary. Supplier declarations "
            "and supporting evidence must be independently verified."
        )
    }
