
import hashlib
import json
from pathlib import Path

from src.user_workspace import get_user_workspace


def load_json(path, default=None):
    if not path.exists():
        return default if default is not None else {}

    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return default if default is not None else {}


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)

    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False)


def make_task_id(task_type, source):
    raw = json.dumps(
        [task_type, source],
        sort_keys=True,
        ensure_ascii=False
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"USER-{digest.upper()}"


def generate_user_actions(report):
    tasks = []

    comparison = report.get("advanced_comparison", {})
    records = comparison.get("records", [])

    for record in records:
        status = record.get("change_status", "UNKNOWN")

        if status in ("UNCHANGED", "METADATA_IGNORED"):
            continue

        source = {
            "change_status": status,
            "change_category": record.get("change_category"),
            "original_text": record.get("original_text", ""),
            "revised_text": record.get("revised_text", ""),
            "original_page": record.get("original_page"),
            "revised_page": record.get("revised_page"),
            "reason": record.get("reason", "")
        }

        if status == "ADDED":
            priority = "HIGH"
            title = "Verify newly added clause"

        elif status == "MODIFIED":
            priority = "HIGH"
            title = "Review modified tender clause"

        elif status == "REMOVED":
            priority = "HIGH"
            title = "Verify explicitly deleted clause"

        elif status == "NOT_MENTIONED_IN_CORRIGENDUM":
            priority = "REVIEW_REQUIRED"
            title = "Verify clause absent from corrigendum"

        else:
            priority = "REVIEW_REQUIRED"
            title = "Manually review uncertain clause"

        tasks.append({
            "task_id": make_task_id("CLAUSE", source),
            "task_type": "CLAUSE_REVIEW",
            "title": title,
            "priority": priority,
            "description": source["reason"],
            "change_status": status,
            "change_category": source["change_category"],
            "original_text": source["original_text"],
            "revised_text": source["revised_text"],
            "original_page": source["original_page"],
            "revised_page": source["revised_page"],
            "evidence_verified": False,
            "decision_status": "PRELIMINARY_RECOMMENDATION"
        })

    impact_records = report.get("supplier_impact", [])

    for record in impact_records:
        source = {
            "tender_id": record.get("tender_id"),
            "field": record.get("field"),
            "original_value": record.get("original_value"),
            "revised_value": record.get("revised_value"),
            "direction": record.get("direction"),
            "recommended_action": record.get("recommended_action")
        }

        tasks.append({
            "task_id": make_task_id("IMPACT", source),
            "task_type": "SUPPLIER_IMPACT",
            "title": "Review supplier impact: " + str(
                record.get("field") or "Tender change"
            ),
            "priority": record.get("impact_level", "REVIEW_REQUIRED"),
            "description": record.get(
                "recommended_action",
                "Verify the tender change manually."
            ),
            "direction": record.get("direction"),
            "original_value": record.get("original_value"),
            "revised_value": record.get("revised_value"),
            "supplier_impact": record.get("supplier_impact"),
            "review_status": record.get("review_status"),
            "evidence_verified": False,
            "decision_status": "PRELIMINARY_RECOMMENDATION"
        })

    return tasks


def get_user_action_plan(user_id, report):
    workspace = get_user_workspace(user_id)

    plan_file = workspace["action_plan_dir"] / "user_action_plan.json"
    tracking_file = workspace["action_plan_dir"] / "action_tracking.json"

    tasks = generate_user_actions(report)
    tracking = load_json(tracking_file, {})

    for task in tasks:
        task_id = task["task_id"]
        task["task_status"] = tracking.get(task_id, "PENDING")

    save_json(plan_file, {
        "tender_id": report.get("tender_id", "UPLOADED_TENDER"),
        "processing_status": report.get("processing_status"),
        "total_actions": len(tasks),
        "actions": tasks,
        "decision_status": "PRELIMINARY_RECOMMENDATIONS",
        "evidence_verified": False
    })

    return tasks


def update_user_action_status(user_id, task_id, status):

    allowed_statuses = {
        "PENDING",
        "IN_PROGRESS",
        "COMPLETED"
    }

    if status not in allowed_statuses:
        raise ValueError("Invalid task status.")

    workspace = get_user_workspace(user_id)

    plan_file = workspace["action_plan_dir"] / "user_action_plan.json"
    tracking_file = workspace["action_plan_dir"] / "action_tracking.json"

    plan = load_json(plan_file, {})
    tracking = load_json(tracking_file, {})

    valid_task_ids = {
        task.get("task_id")
        for task in plan.get("actions", [])
    }

    if task_id not in valid_task_ids:
        raise ValueError("Task does not belong to this user.")

    tracking[task_id] = status

    save_json(tracking_file, tracking)

    return True