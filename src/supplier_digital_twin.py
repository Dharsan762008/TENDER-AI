
import json
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent

PROFILE_TEMPLATE = (
    BASE_DIR
    / "data"
    / "supplier_profiles"
    / "supplier_profile_template.json"
)

REQUIREMENTS_DIR = (
    BASE_DIR
    / "data"
    / "processed"
    / "requirements"
)


def load_supplier_profile(profile_path=PROFILE_TEMPLATE):
    """Load a supplier profile from a JSON file."""

    with open(profile_path, "r", encoding="utf-8") as file:
        return json.load(file)


def load_tender_requirements(tender_id):
    """Load original tender requirements."""

    file_path = (
        REQUIREMENTS_DIR
        / f"{tender_id}_original_requirements.json"
    )

    if not file_path.exists():
        raise FileNotFoundError(
            f"Tender requirements not found: {file_path}"
        )

    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def validate_supplier_profile(profile):
    """Check the basic supplier profile structure."""

    required_sections = [
        "supplier",
        "financial_capability",
        "registrations",
        "certificates",
        "documents",
        "technical_capabilities",
        "past_performance",
        "compliance",
        "operational_capability"
    ]

    missing_sections = [
        section
        for section in required_sections
        if section not in profile
    ]

    return {
        "valid": len(missing_sections) == 0,
        "missing_sections": missing_sections
    }


def compare_turnover(supplier_profile, tender_requirements):
    """Compare supplier turnover with tender turnover requirements."""

    supplier_turnover = supplier_profile.get(
        "financial_capability", {}
    ).get("average_annual_turnover_lakh")

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "turnover":
            continue

        amount = requirement.get(
            "structured_values", {}
        ).get("amount")

        if not amount:
            status = "INSUFFICIENT_DATA"
            required_amount = None
        else:
            import re

            match = re.search(
                r"[\d,]+(?:\.\d+)?",
                amount
            )

            required_amount = (
                float(match.group().replace(",", ""))
                if match else None
            )

            if (
                required_amount is None
                or supplier_turnover is None
                or supplier_turnover <= 0
            ):
                status = "INSUFFICIENT_DATA"
            elif supplier_turnover >= required_amount:
                status = "MATCH"
            else:
                status = "GAP"

        results.append({
            "requirement": requirement.get("value"),
            "required_turnover_lakh": required_amount,
            "supplier_turnover_lakh": supplier_turnover,
            "status": status,
"reason": (
    "Supplier turnover information is missing."
    if status == "INSUFFICIENT_DATA"
    else "Supplier turnover meets the required amount."
    if status == "MATCH"
    else "Supplier turnover is below the required amount."
),
            "source_page": requirement.get("page")
        })

    return results

def compare_experience(supplier_profile, tender_requirements):
    """Compare supplier experience with tender requirements."""

    supplier = supplier_profile.get("supplier", {})
    supplier_experience = supplier.get("similar_work_experience_years")

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "experience":
            continue

        import re

        value = requirement.get("value", "")
        match = re.search(r"(\d+)\s*years?", value, re.IGNORECASE)

        if not match:
            continue

        required_years = int(match.group(1))

        if supplier_experience is None or supplier_experience <= 0:
            status = "INSUFFICIENT_DATA"
        elif supplier_experience >= required_years:
            status = "MATCH"
        else:
            status = "GAP"

        results.append({
            "requirement": value,
            "required_experience_years": required_years,
            "supplier_experience_years": supplier_experience,
            "status": status,
"reason": (
    "Supplier experience information is missing."
    if status == "INSUFFICIENT_DATA"
    else "Supplier meets the required experience."
    if status == "MATCH"
    else "Supplier experience is below the requirement."
),
            "source_page": requirement.get("page")
        })

    return results


def compare_certificates(supplier_profile, tender_requirements):
    """Compare required certificates with supplier-declared certificates."""

    import re

    supplier_certificates = supplier_profile.get("certificates", [])
    inventory_complete = supplier_profile.get(
        "certificates_inventory_complete"
    )

    normalized_certificates = [
        re.sub(r"\s+", " ", cert).strip().lower()
        for cert in supplier_certificates
    ]

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "certificate":
            continue

        value = requirement.get("value", "").strip()
        normalized_value = re.sub(r"\s+", " ", value).lower()

        if any(
            cert in normalized_value or normalized_value in cert
            for cert in normalized_certificates
        ):
            status = "MATCH"
        elif inventory_complete is True:
            status = "GAP"
        else:
            status = "INSUFFICIENT_DATA"

        results.append({
            "requirement": value,
            "supplier_certificates": supplier_certificates,
            "status": status,
            "reason": (
                "Required certificate is available in the supplier profile."
                if status == "MATCH"
                else "Required certificate is not listed in the complete supplier inventory."
                if status == "GAP"
                else "Supplier certificate inventory is incomplete or unverified."
            ),
            "source_page": requirement.get("page")
        })

    return results

def compare_documents(supplier_profile, tender_requirements):
    """Compare individual document names with supplier declarations."""

    import re

    supplier_documents = supplier_profile.get("documents", [])

    inventory_complete = supplier_profile.get(
        "documents_inventory_complete"
    )

    normalized_documents = [
        re.sub(r"\s+", " ", doc).strip().lower()
        for doc in supplier_documents
    ]

    document_keywords = [
        "oem authorization certificate",
        "annual turnover",
        "audited balance sheet",
        "chartered accountant certificate",
        "cost accountant certificate",
        "performance certificate",
        "experience certificate",
        "eligibility certificate",
        "registration certificate",
        "gst certificate",
        "pan card",
        "purchase order",
        "work order"
    ]

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "documents":
            continue

        value = requirement.get("value", "")
        normalized_value = re.sub(r"\s+", " ", value).lower()

        found_documents = [
            keyword for keyword in document_keywords
            if keyword in normalized_value
        ]

        if not found_documents:
            status = "INSUFFICIENT_DATA"
            matched = []
            missing = []

        else:
            matched = [
                doc for doc in found_documents
                if any(
                    doc in supplier_doc or supplier_doc in doc
                    for supplier_doc in normalized_documents
                )
            ]

            missing = [
                doc for doc in found_documents
                if doc not in matched
            ]

            if len(matched) == len(found_documents):
                status = "MATCH"

            elif inventory_complete is True:
                status = "GAP"

            else:
                status = "INSUFFICIENT_DATA"

        results.append({
            "requirement": value,
            "identified_documents": found_documents,
            "matched_documents": matched,
            "missing_documents": missing,
            "status": status,
"reason": (
    "Document requirement could not be identified."
    if not found_documents
    else "Required documents are available in the supplier profile."
    if status == "MATCH"
    else "Required documents are missing from the declared complete inventory."
    if status == "GAP"
    else "Supplier document inventory is incomplete or unverified."
),
            "source_page": requirement.get("page")
        })

    return results

def compare_eligibility(supplier_profile, tender_requirements):
    """Compare supplier registrations with tender eligibility requirements."""

    registrations = supplier_profile.get("registrations", {})

    checks = {
        "mse": registrations.get("is_mse"),
        "startup": registrations.get("is_startup"),
        "dpiit": registrations.get("is_dpiit_registered")
    }

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "eligibility":
            continue

        value = requirement.get("value", "").lower()

        keys = []

        if "mse" in value or "micro" in value or "small enterprise" in value:
            keys.append("mse")

        if "startup" in value or "dpiit" in value:
            keys.append("startup")

        for key in keys:
            supplier_status = checks[key]

            if supplier_status is None:
                status = "INSUFFICIENT_DATA"
            elif supplier_status:
                status = "MATCH"
            else:
                status = "GAP"

            results.append({
                "requirement": requirement.get("value"),
                "registration_type": key,
                "supplier_registered": supplier_status,
                "status": status,
"reason": (
    "Supplier registration information is missing."
    if status == "INSUFFICIENT_DATA"
    else "Supplier meets the registration requirement."
    if status == "MATCH"
    else "Supplier does not meet the registration requirement."
),
                "source_page": requirement.get("page")
            })

    return results

def compare_land_border(supplier_profile, tender_requirements):
    """Check supplier's land-border declaration."""

    declaration = supplier_profile.get(
        "compliance", {}
    ).get("land_border_declaration")

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "eligibility":
            continue

        value = requirement.get("value", "").lower()

        if "land border" not in value:
            continue

        if not declaration:
            status = "INSUFFICIENT_DATA"
        elif declaration.strip().lower() in ("yes", "true", "compliant"):
            status = "MATCH"
        elif declaration.strip().lower() in ("no", "false", "non-compliant"):
            status = "GAP"
        else:
            status = "INSUFFICIENT_DATA"

        results.append({
            "requirement": requirement.get("value"),
            "supplier_declaration": declaration,
            "status": status,
"reason": (
    "Land-border declaration is missing."
    if status == "INSUFFICIENT_DATA"
    else "Supplier declaration indicates compliance."
    if status == "MATCH"
    else "Supplier declaration indicates non-compliance."
),
            "source_page": requirement.get("page")
        })

    return results

def compare_emd(supplier_profile, tender_requirements):
    """Compare supplier EMD capability with tender requirements."""

    financial = supplier_profile.get("financial_capability", {})

    can_pay_emd = financial.get("can_pay_emd")
    exemption_available = financial.get("emd_exemption_available")

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "emd":
            continue

        value = requirement.get("value", "")

        import re

        match = re.search(
            r"(?:EMD Amount|EMD)\s*[:\-]?\s*₹?\s*([\d,]+(?:\.\d+)?)",
            value,
            re.IGNORECASE
        )

        required_amount = (
            float(match.group(1).replace(",", ""))
            if match else None
        )

        if required_amount is None:
            status = "INSUFFICIENT_DATA"
        elif can_pay_emd is True:
            status = "MATCH"
        elif exemption_available is True:
            status = "MATCH"
        elif can_pay_emd is False and exemption_available is False:
            status = "GAP"
        else:
            status = "INSUFFICIENT_DATA"

        results.append({
            "requirement": value,
            "required_emd_amount": required_amount,
            "can_pay_emd": can_pay_emd,
            "exemption_available": exemption_available,
            "status": status,
"reason": (
    "EMD amount or exemption information is missing."
    if status == "INSUFFICIENT_DATA"
    else "Supplier has declared EMD payment or exemption capability."
    if status == "MATCH"
    else "Supplier has declared neither EMD payment nor exemption capability."
),
            "source_page": requirement.get("page")
        })

    return results

def compare_quantity(supplier_profile, tender_requirements):
    """Compare supplier supply capacity with tender quantity."""

    supplier_quantity = supplier_profile.get(
        "past_performance", {}
    ).get("maximum_supply_quantity")

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "quantity":
            continue

        import re

        value = requirement.get("value", "")
        match = re.search(
            r"(?:total\s+quantity|quantity)\s*[:\-]?\s*([\d,]+)",
            value,
            re.IGNORECASE
        )

        if not match:
            continue

        required_quantity = int(match.group(1).replace(",", ""))

        if supplier_quantity is None or supplier_quantity <= 0:
            status = "INSUFFICIENT_DATA"
        elif supplier_quantity >= required_quantity:
            status = "MATCH"
        else:
            status = "GAP"

        results.append({
            "requirement": value,
            "required_quantity": required_quantity,
            "supplier_maximum_quantity": supplier_quantity,
            "status": status,
"reason": (
    "Supplier maximum supply quantity is missing."
    if status == "INSUFFICIENT_DATA"
    else "Supplier supply capacity meets the required quantity."
    if status == "MATCH"
    else "Supplier supply capacity is below the required quantity."
),
            "source_page": requirement.get("page")
        })

    return results

def compare_delivery(supplier_profile, tender_requirements):
    """Compare supplier delivery capacity with tender delivery period."""

    supplier_days = supplier_profile.get(
        "operational_capability", {}
    ).get("delivery_capacity_days")

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "delivery":
            continue

        import re

        value = requirement.get("value", "")

        match = re.search(
            r"(\d+)\s*(?:days?|working days?)",
            value,
            re.IGNORECASE
        )

        if not match:
            continue

        required_days = int(match.group(1))

        if supplier_days is None or supplier_days <= 0:
            status = "INSUFFICIENT_DATA"
        elif supplier_days <= required_days:
            status = "MATCH"
        else:
            status = "GAP"

        results.append({
            "requirement": value,
            "required_delivery_days": required_days,
            "supplier_delivery_capacity_days": supplier_days,
           "status": status,
"reason": (
    "Delivery period or supplier delivery capacity is missing."
    if status == "INSUFFICIENT_DATA"
    else "Supplier delivery capacity meets the required period."
    if status == "MATCH"
    else "Supplier delivery capacity exceeds the required period."
),
            "source_page": requirement.get("page")
        })

    return results

def compare_warranty(supplier_profile, tender_requirements):
    """Compare supplier warranty support with tender requirements."""

    operational = supplier_profile.get("operational_capability", {})

    supplier_years = operational.get("warranty_years_supported")
    certificate_available = operational.get("can_provide_warranty_certificate")

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "warranty":
            continue

        import re

        value = requirement.get("value", "")

        match = re.search(
            r"(\d+)\s*years?",
            value,
            re.IGNORECASE
        )

        if not match:
            continue

        required_years = int(match.group(1))

        if supplier_years is None or supplier_years <= 0:
            status = "INSUFFICIENT_DATA"
        elif supplier_years >= required_years:
            status = "MATCH"
        else:
            status = "GAP"

        results.append({
            "requirement": value,
            "required_warranty_years": required_years,
            "supplier_warranty_years": supplier_years,
            "warranty_certificate_available": certificate_available,
           "status": status,
"reason": (
    "Supplier warranty capability information is missing."
    if status == "INSUFFICIENT_DATA"
    else "Supplier warranty period meets the requirement."
    if status == "MATCH"
    else "Supplier warranty period is below the requirement."
),
            "source_page": requirement.get("page")
        })

    return results


def calculate_supplier_specific_impact(evaluation):
    """Assess supplier-specific impact using capability gaps and evidence status."""

    summary = evaluation.get("summary", {})
    category_summary = evaluation.get("category_summary", {})
    evidence = evaluation.get("evidence_summary", {})

    total = summary.get("total", 0)
    match = summary.get("match", 0)
    gap = summary.get("gap", 0)
    insufficient = summary.get("insufficient_data", 0)

    rejected_documents = evidence.get("rejected_documents", [])
    pending_documents = evidence.get("pending_documents", [])

    affected_categories = [
        category
        for category, result in category_summary.items()
        if result.get("gap", 0) > 0
    ]

    information_categories = [
        category
        for category, result in category_summary.items()
        if result.get("insufficient_data", 0) > 0
    ]

    reasons = []

    if gap > 0:
        reasons.append(
            f"{gap} supplier capability requirement(s) have a GAP."
        )

    if insufficient > 0:
        reasons.append(
            f"{insufficient} requirement(s) have insufficient information."
        )

    if rejected_documents:
        reasons.append(
            f"{len(rejected_documents)} evidence document(s) are rejected."
        )

    if pending_documents:
        reasons.append(
            f"{len(pending_documents)} evidence document(s) are pending verification."
        )

    if total == 0:
        impact_level = "MANUAL_REVIEW"
        reasons.append("No supplier requirements were available for assessment.")

    elif gap > 0 or rejected_documents:
        impact_level = "HIGH"

    elif insufficient > 0 or pending_documents:
        impact_level = "MODERATE"

    else:
        impact_level = "LOW"

    return {
        "impact_level": impact_level,
        "total_requirements": total,
        "matched_requirements": match,
        "capability_gaps": gap,
        "insufficient_information": insufficient,
        "affected_categories": affected_categories,
        "information_required_categories": information_categories,
        "rejected_evidence_count": len(rejected_documents),
        "pending_evidence_count": len(pending_documents),
        "reasons": reasons,
        "assessment_type": "RULE_BASED_SUPPLIER_SPECIFIC_IMPACT",
        "notice": (
            "Preliminary supplier-specific assessment. "
            "Not an official tender eligibility decision."
        )
    }


def calculate_supplier_readiness(summary):
    """Calculate indicative readiness and assessment coverage."""

    total = summary["total"]
    match = summary["match"]
    gap = summary["gap"]

    assessed = match + gap

    readiness_score = (
        round((match / assessed) * 100, 2)
        if assessed > 0 else None
    )

    if readiness_score is None:
        readiness_level = "NOT_ASSESSED"
    elif readiness_score >= 80:
        readiness_level = "HIGH"
    elif readiness_score >= 60:
        readiness_level = "MODERATE"
    else:
        readiness_level = "LOW"

    assessment_coverage = (
        round((assessed / total) * 100, 2)
        if total > 0 else 0
    )

    return {
        "readiness_score": readiness_score,
        "readiness_level": readiness_level,
        "assessment_coverage": assessment_coverage,
        "assessed_requirements": assessed,
        "total_requirements": total,
        "score_type": "INDICATIVE_NOT_OFFICIAL_ELIGIBILITY"
    }


def evaluate_supplier_for_tender(supplier_profile, tender_requirements):
    """Run supplier comparisons and report evidence verification status."""

    results = {
        "turnover": compare_turnover(supplier_profile, tender_requirements),
        "experience": compare_experience(supplier_profile, tender_requirements),
        "certificates": compare_certificates(supplier_profile, tender_requirements),
        "documents": compare_documents(supplier_profile, tender_requirements),
        "eligibility": compare_eligibility(supplier_profile, tender_requirements),
        "land_border": compare_land_border(supplier_profile, tender_requirements),
        "emd": compare_emd(supplier_profile, tender_requirements),
        "quantity": compare_quantity(supplier_profile, tender_requirements),
        "delivery": compare_delivery(supplier_profile, tender_requirements),
        "warranty": compare_warranty(supplier_profile, tender_requirements),
        "technical": compare_technical_capabilities(supplier_profile, tender_requirements)
    }

    all_results = [
        item
        for category_results in results.values()
        for item in category_results
    ]

    summary = {
        "total": len(all_results),
        "match": sum(item["status"] == "MATCH" for item in all_results),
        "gap": sum(item["status"] == "GAP" for item in all_results),
        "insufficient_data": sum(
            item["status"] == "INSUFFICIENT_DATA"
            for item in all_results
        )
    }

    category_summary = {}

    for category, items in results.items():
        category_summary[category] = {
            "total": len(items),
            "match": sum(item["status"] == "MATCH" for item in items),
            "gap": sum(item["status"] == "GAP" for item in items),
            "insufficient_data": sum(
                item["status"] == "INSUFFICIENT_DATA"
                for item in items
            )
        }

    readiness = calculate_supplier_readiness(summary)
    evidence = supplier_profile.get("evidence", {})
    verification_status = evidence.get("verification_status", "PENDING")

    for category_results in results.values():
        for item in category_results:
            item["data_source"] = "SUPPLIER_DECLARED"
            item["evidence_verification_status"] = verification_status

    return {
        "summary": summary,
        "category_summary": category_summary,
        "category_results": results,
        "readiness": readiness,
        "evidence_summary": {
            "verification_status": evidence.get(
                "verification_status", "PENDING"
            ),
            "verified_documents": evidence.get("verified_documents", []),
            "pending_documents": evidence.get("pending_documents", []),
            "rejected_documents": evidence.get("rejected_documents", []),
            "verification_notes": evidence.get("verification_notes", "")
        }
    }



def compare_technical_capabilities(supplier_profile, tender_requirements):
    """Compare identifiable technical requirements with supplier capabilities."""

    capabilities = supplier_profile.get(
        "technical_capabilities", {}
    )

    supplier_categories = [
        item.strip().lower()
        for item in capabilities.get("product_categories", [])
    ]

    inventory_complete = capabilities.get("inventory_complete")

    results = []

    for requirement in tender_requirements:
        if requirement.get("type") != "technical":
            continue

        value = requirement.get("value", "").strip().lower()

        identifiable = [
            item for item in supplier_categories
            if item and item in value
        ]

        if identifiable:
            status = "MATCH"
            matched = identifiable
            missing = []
        else:
            status = "INSUFFICIENT_DATA"
            matched = []
            missing = []

        results.append({
            "requirement": requirement.get("value"),
            "matched_categories": matched,
            "missing_categories": missing,
            "inventory_complete": inventory_complete,
           "status": status,
"reason": (
    "Technical product specifications are not available for comparison."
    if status == "INSUFFICIENT_DATA"
    else "Supplier product category matches the identified requirement."
    if status == "MATCH"
    else "Supplier product category does not match the requirement."
),
            "source_page": requirement.get("page")
        })

    return results
