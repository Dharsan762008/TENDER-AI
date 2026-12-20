
import json
import hashlib
import csv
from datetime import datetime, timedelta
from pathlib import Path

# ============================================================
# PATHS AND CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"
IMPROVEMENTS_DIR = BASE_DIR / "data" / "processed" / "supplier_improvements"
RISK_DIR = BASE_DIR / "data" / "processed" / "risk"
PREDICTION_DIR = BASE_DIR / "data" / "processed" / "predictions"
EXPLAINABLE_DIR = BASE_DIR / "data" / "processed" / "explainable_intelligence"

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "action_planner"
TRACKING_FILE = OUTPUT_DIR / "action_tracking.json"

SUPPLIER_PROFILE_FILE = (
    BASE_DIR
    / "data"
    / "supplier_profiles"
    / "records"
    / "ABC_Technologies_Pvt_Ltd.json"
)

TENDER_IDS = [f"TENDER_{i:03d}" for i in range(1, 6)]

REQUIREMENT_CATEGORIES = {
    "FINANCIAL",
    "ELIGIBILITY",
    "TECHNICAL",
    "DOCUMENTATION"
}


# ============================================================
# PRIORITY ENGINE
# ============================================================


PRIORITY_SCORES = {
    "CRITICAL": 100,
    "HIGH": 90,
    "REVIEW_REQUIRED": 80,
    "VERIFY": 75,
    "MEDIUM": 60,
    "LOW": 30,
    "INFO": 10
}


def normalize_priority(value):
    value = str(value or "VERIFY").upper()

    if value in PRIORITY_SCORES:
        return value

    if value in ("REVIEW", "MANUAL_REVIEW_REQUIRED"):
        return "REVIEW_REQUIRED"

    return "VERIFY"


def get_priority_score(priority):
    return PRIORITY_SCORES.get(normalize_priority(priority), 50)



def calculate_urgency(action):
    """
    Calculate a conservative planning urgency score.
    Verification requirements do not automatically increase urgency.
    This is not an official tender deadline or eligibility score.
    """

    base_score = get_priority_score(action.get("priority"))

    urgency_score = base_score

    if urgency_score >= 95:
        urgency_level = "CRITICAL"
    elif urgency_score >= 85:
        urgency_level = "HIGH"
    elif urgency_score >= 75:
        urgency_level = "URGENT"
    elif urgency_score >= 60:
        urgency_level = "MEDIUM"
    else:
        urgency_level = "LOW"

    return {
        "urgency_score": urgency_score,
        "urgency_level": urgency_level,
        "urgency_factors": {
            "base_priority_score": base_score,
            "verification_adjustment": 0,
            "evidence_adjustment": 0,
            "scoring_note": (
                "Verification flags do not independently increase urgency."
            )
        }
    }



def get_task_due_date(priority, created_at):
    priority = normalize_priority(priority)

    days = {
        "CRITICAL": 0,
        "HIGH": 1,
        "REVIEW_REQUIRED": 1,
        "VERIFY": 2,
        "MEDIUM": 3,
        "LOW": 7,
        "INFO": 14
    }

    return (
        created_at + timedelta(days=days.get(priority, 2))
    ).date().isoformat()



# ============================================================
# JSON UTILITIES
# ============================================================

def load_json(path):
    path = Path(path)

    if not path.exists():
        return {}

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as error:
        raise ValueError(f"Unable to read {path}: {error}")


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text(
        json.dumps(data, indent=4, ensure_ascii=False),
        encoding="utf-8"
    )


def get_records(data, key):
    records = data.get(key, [])
    return records if isinstance(records, list) else []


def make_action_id(tender_id, category, unique_key):
    raw = f"{tender_id}|{category}|{unique_key}"

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()[:16]


# ============================================================
# TRACKING DATA
# ============================================================

def load_tracking():
    if not TRACKING_FILE.exists():
        return {}

    data = load_json(TRACKING_FILE)

    return data if isinstance(data, dict) else {}


def preserve_tracking(action):
    tracking = load_tracking()
    previous = tracking.get(action["action_id"], {})

    action["task_status"] = previous.get(
        "task_status", "PENDING"
    )

    action["assigned_to"] = previous.get(
        "assigned_to", ""
    )

    action["task_notes"] = previous.get(
        "task_notes", ""
    )

    action["completed_at"] = previous.get(
        "completed_at"
    )

    action["task_due_date"] = previous.get(
        "task_due_date",
        action["task_due_date"]
    )

    return action


# ============================================================
# ACTION CREATION
# ============================================================

def create_action(
    tender_id,
    category,
    unique_key,
    title,
    recommended_action,
    priority="VERIFY",
    reason="",
    event_type=None,
    supplier_impact="",
    source_report="",
    source_page=None,
    evidence_verified=False,
    human_verification_required=True
):
    created_at = datetime.now()
    priority = normalize_priority(priority)

    action = {
        "action_id": make_action_id(
            tender_id, category, unique_key
        ),
        "tender_id": tender_id,
        "action_title": str(title or category),
        "category": category,
        "event_type": event_type,
        "priority": priority,
        "priority_score": get_priority_score(priority),
        "recommended_action": str(recommended_action or ""),
        "reason": str(reason or ""),
        "supplier_impact": str(supplier_impact or ""),
        "source_reports": [source_report] if source_report else [],
        "source_pages": [source_page] if source_page else [],
        "evidence_verified": bool(evidence_verified),
        "human_verification_required": bool(
            human_verification_required
        ),
        "created_at": created_at.isoformat(timespec="seconds"),
        "task_due_date": get_task_due_date(
            priority, created_at
        )
    }

    urgency = calculate_urgency(action)

    action.update(urgency)

    return preserve_tracking(action)


def merge_source(action, source_report, source_page=None):
    if source_report and source_report not in action["source_reports"]:
        action["source_reports"].append(source_report)

    if source_page and source_page not in action["source_pages"]:
        action["source_pages"].append(source_page)

def load_supplier_profile():
    if not SUPPLIER_PROFILE_FILE.exists():
        return {}

    profile = load_json(SUPPLIER_PROFILE_FILE)

    return profile if isinstance(profile, dict) else {}


# ============================================================
# TENDER INPUT LOADING
# ============================================================

def load_tender_inputs(tender_id):
    return {
        "unified": load_json(
            CHANGES_DIR / f"{tender_id}_unified_intelligence_report.json"
        ),
        "actions": load_json(
            CHANGES_DIR / f"{tender_id}_supplier_actions.json"
        ),
        "improvements": load_json(
            IMPROVEMENTS_DIR / f"{tender_id}_supplier_improvements.json"
        ),
        "risks": load_json(
            RISK_DIR / f"{tender_id}_risk_intelligence.json"
        ),
        "predictions": load_json(
            PREDICTION_DIR / f"{tender_id}_change_impact_prediction.json"
        ),
        "explainable": load_json(
            EXPLAINABLE_DIR / f"{tender_id}_explainable_report.json"
        )
    }


# ============================================================
# UNIFIED ACTION IDENTIFICATION
# ============================================================

def build_tender_actions(tender_id):
    reports = load_tender_inputs(tender_id)
    supplier_profile = load_supplier_profile()

    supplier_details = supplier_profile.get("supplier", {})
    supplier_evidence = supplier_profile.get("evidence", {})

    supplier_past_performance = supplier_profile.get(
        "past_performance", {}
    )

    supplier_registrations = supplier_profile.get(
        "registrations", {}
    )

    supplier_compliance = supplier_profile.get(
        "compliance", {}
    )

    supplier_operational = supplier_profile.get(
        "operational_capability", {}
    )

    supplier_experience_years = supplier_details.get(
        "years_of_experience"
    )

    supplier_similar_work_experience = supplier_details.get(
        "similar_work_experience_years"
    )

    supplier_completed_projects = supplier_past_performance.get(
        "completed_projects"
    )

    supplier_similar_products = supplier_past_performance.get(
        "similar_products_supplied", []
    )

    supplier_performance_certificates = supplier_past_performance.get(
        "performance_certificates_available"
    )

    supplier_delivery_capacity_days = supplier_operational.get(
        "delivery_capacity_days"
    )

    supplier_warranty_years = supplier_operational.get(
        "warranty_years_supported"
    )

    supplier_warranty_certificate = supplier_operational.get(
        "can_provide_warranty_certificate"
    )



    supplier_financial_capability = supplier_profile.get(
        "financial_capability", {}
    )

    supplier_can_pay_emd = supplier_financial_capability.get(
        "can_pay_emd"
    )

    supplier_emd_exemption_available = (
        supplier_financial_capability.get(
            "emd_exemption_available"
        )
    )

    supplier_emd_exemption_category = (
        supplier_financial_capability.get(
            "emd_exemption_category", ""
        )
    )

    supplier_performance_security_capability = (
        supplier_financial_capability.get(
            "performance_security_capability"
        )
    )

    supplier_annual_turnover_lakh = (
        supplier_financial_capability.get(
            "average_annual_turnover_lakh"
        )
    )

    supplier_turnover_financial_years = (
        supplier_financial_capability.get(
            "turnover_financial_years", []
        )
    )

    supplier_technical_capabilities = supplier_profile.get(
        "technical_capabilities", {}
    )

    supplier_maximum_supply_quantity = supplier_past_performance.get(
        "maximum_supply_quantity"
    )

    supplier_products = supplier_technical_capabilities.get(
        "products", []
    )

    supplier_product_categories = supplier_technical_capabilities.get(
        "product_categories", []
    )

    supplier_name = supplier_details.get(
        "company_name", "UNKNOWN_SUPPLIER"
    )

    supplier_evidence_summary = {
        "overall_status": supplier_evidence.get(
            "verification_status", "UNKNOWN"
        ),
        "verified_count": len(
            supplier_evidence.get("verified_documents", [])
        ),
        "rejected_count": len(
            supplier_evidence.get("rejected_documents", [])
        ),
        "pending_count": len(
            supplier_evidence.get("pending_documents", [])
        )
    }

    actions_by_key = {}

    # --------------------------------------------------------
    # 1. DATE CHANGE ACTIONS
    # --------------------------------------------------------

    for record in get_records(
        reports["unified"], "date_changes"
    ):
        event = record.get("event_type", "UNKNOWN_EVENT")
        key = f"EVENT:{event}"

        action = create_action(
            tender_id=tender_id,
            category="DEADLINE_OR_DATE_CHANGE",
            unique_key=key,
            title=event,
            recommended_action=record.get("recommended_action"),
            priority=record.get("priority"),
            reason=record.get("interpretation"),
            event_type=event,
            supplier_impact=record.get("supplier_impact"),
            source_report="UNIFIED_INTELLIGENCE",
            source_page=record.get("original_page")
        )

        actions_by_key[key] = action

    # --------------------------------------------------------
    # 2. EXISTING SUPPLIER ACTIONS
    # Merge with matching date-change actions.
    # --------------------------------------------------------

    for record in get_records(
        reports["actions"], "recommendations"
    ):
        event = record.get("event_type", "UNKNOWN_EVENT")
        key = f"EVENT:{event}"

        if key in actions_by_key:
            action = actions_by_key[key]

            merge_source(
                action,
                "SUPPLIER_ACTIONS",
                record.get("original_page")
            )

            if not action["recommended_action"]:
                action["recommended_action"] = record.get(
                    "recommended_action", ""
                )

        else:
            actions_by_key[key] = create_action(
                tender_id=tender_id,
                category="SUPPLIER_ACTION",
                unique_key=key,
                title=event,
                recommended_action=record.get("recommended_action"),
                priority=record.get("priority"),
                reason=record.get("supplier_impact"),
                event_type=event,
                supplier_impact=record.get("supplier_impact"),
                source_report="SUPPLIER_ACTIONS",
                source_page=record.get("original_page")
            )

    # --------------------------------------------------------
    # 3. RISK REGISTER
    # Merge risk records with matching event actions.
    # --------------------------------------------------------

    for record in get_records(
        reports["risks"], "risk_register"
    ):
        event = record.get("event_type")
        risk_id = record.get("risk_id")

        category = record.get("category")

        if event:
            key = f"EVENT:{event}"
        elif category in REQUIREMENT_CATEGORIES:
            key = f"UNVERIFIED_REQUIREMENT:{category}"
        else:
            key = f"RISK:{risk_id}"

        if key in actions_by_key:
            action = actions_by_key[key]

            merge_source(action, "RISK_INTELLIGENCE")

            action["human_verification_required"] = (
                action["human_verification_required"]
                or not record.get("evidence_verified", False)
            )

            risk_priority = normalize_priority(
                record.get("risk_level")
            )

            if get_priority_score(risk_priority) > action["priority_score"]:
                action["priority"] = risk_priority
                action["priority_score"] = get_priority_score(
                    risk_priority
                )

                urgency = calculate_urgency(action)
                action.update(urgency)

            if not action["reason"]:
                action["reason"] = record.get("reason", "")

        else:
            actions_by_key[key] = create_action(
                tender_id=tender_id,
                category=(
                    "UNVERIFIED_REQUIREMENT"
                    if category in REQUIREMENT_CATEGORIES
                    else "TENDER_RISK"
                ),
                unique_key=key,
                title=(
                    f"Verify {category} requirements"
                    if category in REQUIREMENT_CATEGORIES
                    else event or risk_id
                ),
                recommended_action=record.get("recommended_action"),
                priority=record.get("risk_level"),
                reason=record.get("reason"),
                event_type=event,
                source_report="RISK_INTELLIGENCE",
                evidence_verified=record.get("evidence_verified", False)
            )

            if category in REQUIREMENT_CATEGORIES:
                actions_by_key[key]["original_evidence_count"] = (
                    record.get("original_evidence_count")
                )
                actions_by_key[key]["revised_evidence_count"] = (
                    record.get("revised_evidence_count")
                )

    # --------------------------------------------------------
    # 4. DEADLINE PREDICTIONS
    # --------------------------------------------------------

    for record in get_records(
        reports["predictions"], "deadline_assessments"
    ):
        field = record.get("field", "UNKNOWN_FIELD")
        key = f"DEADLINE_PREDICTION:{field}"

        actions_by_key[key] = create_action(
            tender_id=tender_id,
            category="PREDICTED_DEADLINE_IMPACT",
            unique_key=key,
            title=field,
            recommended_action=record.get("recommended_action"),
            priority=record.get("impact_level"),
            reason=record.get("reason"),
            source_report="CHANGE_IMPACT_PREDICTION"
        )

    # --------------------------------------------------------
    # 5. UNVERIFIED REQUIREMENT IMPACTS
    # --------------------------------------------------------

    for record in get_records(
    reports["predictions"], "unverified_requirement_impacts"
):
        category = record.get("category", "UNKNOWN")
        key = f"UNVERIFIED_REQUIREMENT:{category}"

        if key in actions_by_key:
            action = actions_by_key[key]

            merge_source(
                action,
                "CHANGE_IMPACT_PREDICTION"
            )

            action["original_evidence_count"] = (
                record.get("original_evidence_count")
            )

            action["revised_evidence_count"] = (
                record.get("revised_evidence_count")
            )

        else:
            actions_by_key[key] = create_action(
                tender_id=tender_id,
                category="UNVERIFIED_REQUIREMENT",
                unique_key=key,
                title=f"Verify {category} requirements",
                recommended_action=(
                    "Compare the original and revised tender documents "
                    "and verify the requirement on the official tender page."
                ),
                priority="VERIFY",
                reason=record.get("reason"),
                source_report="CHANGE_IMPACT_PREDICTION"
            )

    # --------------------------------------------------------
    # 6. SUPPLIER IMPROVEMENT ACTIONS
    # Keep distinct requirements as separate supplier tasks.
    # --------------------------------------------------------

    for index, record in enumerate(
        get_records(reports["improvements"], "recommendations")
    ):
        category = record.get("category", "UNKNOWN")
        requirement = record.get("requirement", "")
        unique_key = (
            f"SUPPLIER:{category}:{requirement}:{index}"
        )

        actions_by_key[unique_key] = create_action(
            tender_id=tender_id,
            category="SUPPLIER_IMPROVEMENT",
            unique_key=unique_key,
            title=f"Supplier improvement: {category}",
            recommended_action=record.get("recommended_action"),
            priority=record.get("priority"),
            reason=record.get("status"),
            supplier_impact=record.get("action_type"),
            source_report="SUPPLIER_IMPROVEMENTS",
            source_page=record.get("source_page"),
            evidence_verified=(
                record.get("evidence_verification_status") == "VERIFIED"
            ),
            human_verification_required=(
                record.get("evidence_verification_status") != "VERIFIED"
            )
        )

        action = actions_by_key[unique_key]

        action["supplier_name"] = supplier_name
        action["supplier_profile_reference"] = str(
            SUPPLIER_PROFILE_FILE.relative_to(BASE_DIR)
        )
        action["supplier_capability_category"] = category
        action["supplier_requirement"] = requirement
        action["supplier_maximum_supply_quantity"] = (
            supplier_maximum_supply_quantity
        )

        action["supplier_annual_turnover_lakh"] = (
            supplier_annual_turnover_lakh
        )

        action["supplier_turnover_financial_years"] = (
            supplier_turnover_financial_years.copy()
        )

        if category.lower() in ["turnover", "financial"]:
            try:
                import re

                numbers = re.findall(
                    r"\d+(?:\.\d+)?",
                    str(requirement).replace(",", "")
                )

                required_turnover = (
                    float(numbers[-1]) if numbers else None
                )

                action["supplier_required_turnover_lakh"] = (
                    required_turnover
                )

                if (
                    required_turnover is not None
                    and supplier_annual_turnover_lakh is not None
                ):
                    action["supplier_turnover_gap_lakh"] = max(
                        0,
                        required_turnover
                        - float(supplier_annual_turnover_lakh)
                    )
                else:
                    action["supplier_turnover_gap_lakh"] = None

            except (ValueError, TypeError, IndexError):
                action["supplier_required_turnover_lakh"] = None
                action["supplier_turnover_gap_lakh"] = None

        action["supplier_products"] = supplier_products.copy()

        action["supplier_product_categories"] = (
            supplier_product_categories.copy()
        )

        if category.lower() == "quantity":
            try:
                required_quantity = float(
                    str(requirement).split()[-1].replace(",", "")
                )

                if supplier_maximum_supply_quantity is not None:
                    action["supplier_quantity_gap"] = max(
                        0,
                        required_quantity
                        - float(supplier_maximum_supply_quantity)
                    )
                else:
                    action["supplier_quantity_gap"] = None

            except (ValueError, TypeError, IndexError):
                action["supplier_quantity_gap"] = None
        action["supplier_match_status"] = record.get("status")
        action["supplier_evidence_status"] = (
            record.get("evidence_verification_status", "UNKNOWN")
        )

        if category.lower() == "emd":
            action["supplier_can_pay_emd"] = supplier_can_pay_emd
            action["supplier_emd_exemption_available"] = (
                supplier_emd_exemption_available
            )
            action["supplier_emd_exemption_category"] = (
                supplier_emd_exemption_category
            )
            action["supplier_performance_security_capability"] = (
                supplier_performance_security_capability
            )
            action["emd_capability_note"] = (
                "Supplier profile declares general EMD capability. "
                "Tender-specific EMD amount, payment proof and exemption "
                "eligibility must be verified manually."
            )

        action["supplier_evidence_summary"] = (
            supplier_evidence_summary.copy()
        )

        action["supplier_registrations"] = (
            supplier_registrations.copy()
        )

        action["supplier_land_border_declaration"] = (
            supplier_compliance.get("land_border_declaration")
        )

        action["supplier_local_content_percentage"] = (
            supplier_compliance.get("local_content_percentage")
        )

        action["supplier_experience_years"] = (
            supplier_experience_years
        )

        action["supplier_similar_work_experience_years"] = (
            supplier_similar_work_experience
        )

        action["supplier_completed_projects"] = (
            supplier_completed_projects
        )

        action["supplier_similar_products"] = (
            supplier_similar_products.copy()
        )

        action["supplier_performance_certificates_available"] = (
            supplier_performance_certificates
        )

        action["supplier_delivery_capacity_days"] = (
            supplier_delivery_capacity_days
        )

        action["supplier_warranty_years_supported"] = (
            supplier_warranty_years
        )

        action["supplier_can_provide_warranty_certificate"] = (
            supplier_warranty_certificate
        )

    # --------------------------------------------------------
    # 7. EXPLAINABLE INTELLIGENCE
    # Attach explanations to existing actions.
    # Do not create duplicate tasks.
    # --------------------------------------------------------

    for record in get_records(
        reports["explainable"], "explanations"
    ):
        risk_id = record.get("risk_id")
        event = record.get("event_type")
        field = record.get("field")
        category = record.get("category")

        if category in REQUIREMENT_CATEGORIES:
            key = f"UNVERIFIED_REQUIREMENT:{category}"

        elif event:
            key = f"EVENT:{event}"

        elif field:
            key = f"DEADLINE_PREDICTION:{field}"

        elif risk_id:
            key = f"RISK:{risk_id}"

        else:
            key = None

        if key and key in actions_by_key:
            action = actions_by_key[key]

            merge_source(
                action,
                "EXPLAINABLE_INTELLIGENCE"
            )

            action["human_verification_required"] = (
                action["human_verification_required"]
                or record.get("human_verification_required", True)
            )

            if not action.get("reason"):
                action["reason"] = record.get("why_identified", "")

            action.setdefault("explanations", []).append({
    "explanation_type": record.get("explanation_type"),
    "why_identified": record.get("why_identified"),

    "identified_status": (
        record.get("identified_status")
        or record.get("status")
        or record.get("review_status")
        or "NOT_PROVIDED_BY_SOURCE"
    ),

    "supporting_original_evidence": (
        record.get("supporting_original_evidence")
    ),

    "supporting_revised_evidence": (
        record.get("supporting_revised_evidence")
    ),

    "original_value": record.get("original_value"),
    "revised_value": record.get("revised_value"),

    "original_evidence_count": record.get(
        "original_evidence_count"
    ),

    "revised_evidence_count": record.get(
        "revised_evidence_count"
    ),

        "evidence_availability": {
        "original": (
            "AVAILABLE"
            if record.get("supporting_original_evidence")
            else "NOT_PROVIDED_BY_SOURCE"
        ),
        "revised": (
            "AVAILABLE"
            if record.get("supporting_revised_evidence")
            else "NOT_PROVIDED_BY_SOURCE"
        )
    }
})


    # --------------------------------------------------------
    # COMPLETE MISSING SUPPLIER IMPACT EXPLANATIONS
    # --------------------------------------------------------

    for action in actions_by_key.values():

        if action.get("supplier_impact"):
            continue

        category = action.get("category")
        reason = action.get("reason", "")

        if category == "UNVERIFIED_REQUIREMENT":
            requirement_category = action.get(
                "action_title", ""
            ).replace("Verify ", "").replace(
                " requirements", ""
            )

            action["supplier_impact"] = (
                f"The {requirement_category.lower()} requirement "
                "could not be confirmed against the revised tender "
                "information. The supplier should verify the official "
                "corrigendum before making eligibility or bid decisions."
            )

        elif category == "PREDICTED_DEADLINE_IMPACT":
            action["supplier_impact"] = (
                "The tender schedule may affect the supplier's "
                "preparation timeline. The supplier should review "
                "the original and revised date evidence and confirm "
                "the official schedule before planning activities."
            )

        else:
            action["supplier_impact"] = (
                "The supplier impact has not been established "
                "from the available information. Manual verification "
                "is required."
            )

    # --------------------------------------------------------
    # FINAL ACTION LIST
    # --------------------------------------------------------

    actions = list(actions_by_key.values())

    actions.sort(
        key=lambda item: (
            -item["urgency_score"],
            -item["priority_score"],
            item["task_due_date"],
            item["action_title"]
        )
    )

    return actions


# ============================================================
# ALL-TENDER ACTION PLAN
# ============================================================

def generate_smart_action_plan():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    all_actions = []
    tender_summaries = []

    for tender_id in TENDER_IDS:
        actions = build_tender_actions(tender_id)
        all_actions.extend(actions)

        tender_summaries.append({
            "tender_id": tender_id,
            "total_actions": len(actions),
            "high_priority": sum(
                1 for a in actions
                if a["priority"] in ("CRITICAL", "HIGH")
            ),
            "verification_required": sum(
                1 for a in actions
                if a["human_verification_required"]
            ),
            "pending_tasks": sum(
                1 for a in actions
                if a["task_status"] == "PENDING"
            )
        })
    all_actions.sort(
        key=lambda item: (
            -item["urgency_score"],
            -item["priority_score"],
            item["tender_id"],
            item["task_due_date"]
        )
    )

    report = {
        "report_title": "TENDER AI Smart Action Planner",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "engine_version": "1.0",
        "tenders_analyzed": len(TENDER_IDS),
        "total_actions": len(all_actions),
        "priority_summary": {
            priority: sum(
                1 for a in all_actions
                if a["priority"] == priority
            )
            for priority in PRIORITY_SCORES
        },
        "tender_summaries": tender_summaries,
        "actions": all_actions,
        "limitations": [
            "Priority and task due dates are rule-based planning estimates.",
            "Task due dates are not official tender deadlines.",
            "Official tender information must be manually verified.",
            "Supplier recommendations depend on the available supplier profile and evidence.",
            "The planner does not make final eligibility decisions."
        ]
    }

    save_json(
        OUTPUT_DIR / "smart_action_plan.json",
        report
    )

    tracking = load_tracking()

    for action in all_actions:
        tracking[action["action_id"]] = {
            "task_status": action["task_status"],
            "assigned_to": action["assigned_to"],
            "task_notes": action["task_notes"],
            "completed_at": action["completed_at"],
            "task_due_date": action["task_due_date"]
        }

    save_json(TRACKING_FILE, tracking)

    csv_path = OUTPUT_DIR / "smart_action_plan.csv"

    fieldnames = []
    for action in all_actions:
        for key in action:
            if key not in fieldnames:
                fieldnames.append(key)

    with csv_path.open(
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as csv_file:
        if fieldnames:
            writer = csv.DictWriter(
                csv_file,
                fieldnames=fieldnames,
                extrasaction="ignore"
            )
            writer.writeheader()
            writer.writerows(all_actions)

    print("SMART ACTION PLANNER COMPLETED")
    print("Tenders analyzed:", len(TENDER_IDS))
    print("Total actions:", len(all_actions))
    print("Output:", OUTPUT_DIR)
    print("\nPRIORITY SUMMARY:")

    for priority, count in report["priority_summary"].items():
        print(priority, ":", count)

    print("\nTENDER SUMMARY:")

    for summary in tender_summaries:
        print(summary)


if __name__ == "__main__":
    generate_smart_action_plan()
