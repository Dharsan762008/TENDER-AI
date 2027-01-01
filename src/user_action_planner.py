from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from src import user_workspace


ALLOWED_TASK_STATUSES = frozenset({"PENDING", "IN_PROGRESS", "COMPLETED"})


def _read_json_strict(path: Path, default: Any = None) -> Any:
    """Read JSON from path; raise on corruption instead of wiping data."""
    if user_workspace.is_link_or_junction(path):
        raise ValueError("Action plan file must not be a symbolic link.")

    if not path.exists():
        return {} if default is None else default

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def load_json(path: Path, default: Any = None) -> Any:
    """Safely load JSON for read-only views."""
    try:
        return _read_json_strict(path, default=default)
    except (json.JSONDecodeError, OSError, ValueError):
        return {} if default is None else default


def save_json(path: Path, data: Any, *, allowed_dir: Path | None = None) -> Path:
    """Atomically write JSON data to path."""
    return user_workspace.atomic_write_json(
        path,
        data,
        allowed_dir=allowed_dir,
    )


def make_task_id(task_type: str, source: dict[str, Any]) -> str:
    raw = json.dumps(
        [task_type, source],
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"USER-{digest.upper()}"


def generate_user_actions(report: dict[str, Any]) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []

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
            "reason": record.get("reason", ""),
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

        tasks.append(
            {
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
                "decision_status": "PRELIMINARY_RECOMMENDATION",
            }
        )

    impact_records = report.get("supplier_impact", [])

    for record in impact_records:
        source = {
            "tender_id": record.get("tender_id"),
            "field": record.get("field"),
            "original_value": record.get("original_value"),
            "revised_value": record.get("revised_value"),
            "direction": record.get("direction"),
            "recommended_action": record.get("recommended_action"),
        }

        tasks.append(
            {
                "task_id": make_task_id("IMPACT", source),
                "task_type": "SUPPLIER_IMPACT",
                "title": "Review supplier impact: "
                + str(record.get("field") or "Tender change"),
                "priority": record.get("impact_level", "REVIEW_REQUIRED"),
                "description": record.get(
                    "recommended_action",
                    "Verify the tender change manually.",
                ),
                "direction": record.get("direction"),
                "original_value": record.get("original_value"),
                "revised_value": record.get("revised_value"),
                "supplier_impact": record.get("supplier_impact"),
                "review_status": record.get("review_status"),
                "evidence_verified": False,
                "decision_status": "PRELIMINARY_RECOMMENDATION",
            }
        )

    return tasks


def _get_action_files(user_id: Any) -> tuple[Path, Path, Path]:
    workspace = user_workspace.initialize_user_workspace(user_id)
    action_dir = workspace["action_plan_dir"]
    plan_file = user_workspace.resolve_path_within(
        action_dir, "user_action_plan.json"
    )
    tracking_file = user_workspace.resolve_path_within(
        action_dir, "action_tracking.json"
    )
    return action_dir, plan_file, tracking_file


def _enforce_ownership(user_id: Any, actor_user_id: Any, resource: str) -> None:
    """Enforce backend ownership when an explicit actor_user_id is supplied."""
    if actor_user_id is None:
        return
    from src.authentication import require_resource_ownership

    require_resource_ownership(
        actor_user_id,
        user_id,
        allow_admin=False,
        resource=resource,
    )


def get_user_action_plan(
    user_id: Any,
    report: dict[str, Any],
    *,
    actor_user_id: Any = None,
) -> list[dict[str, Any]]:
    """Build and persist a user-isolated action plan without redundant writes."""
    _enforce_ownership(user_id, actor_user_id, "action_plan")
    if not isinstance(report, dict):
        raise ValueError("Report must be a dictionary.")

    tasks = generate_user_actions(report)

    with user_workspace.workspace_lock(user_id, "action_plan"):
        action_dir, plan_file, tracking_file = _get_action_files(user_id)
        tracking = load_json(tracking_file, {})
        if not isinstance(tracking, dict):
            tracking = {}

        for task in tasks:
            task["task_status"] = tracking.get(task["task_id"], "PENDING")

        payload = {
            "tender_id": report.get("tender_id", "UPLOADED_TENDER"),
            "processing_status": report.get("processing_status"),
            "total_actions": len(tasks),
            "actions": tasks,
            "decision_status": "PRELIMINARY_RECOMMENDATIONS",
            "evidence_verified": False,
        }

        existing_plan = load_json(plan_file, None)
        if existing_plan != payload:
            save_json(plan_file, payload, allowed_dir=action_dir)

    return tasks


def update_user_action_status(
    user_id: Any,
    task_id: str,
    status: str,
    *,
    actor_user_id: Any = None,
) -> bool:
    """Update a task status strictly for the owning user with atomic locking."""
    _enforce_ownership(user_id, actor_user_id, "action_plan")
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("Invalid task ID.")

    if status not in ALLOWED_TASK_STATUSES:
        raise ValueError("Invalid task status.")

    with user_workspace.workspace_lock(user_id, "action_plan"):
        action_dir, plan_file, tracking_file = _get_action_files(user_id)

        plan = _read_json_strict(plan_file, {})
        if not isinstance(plan, dict):
            raise ValueError("User action plan is corrupted.")

        valid_task_ids = {
            task.get("task_id")
            for task in plan.get("actions", [])
            if isinstance(task, dict)
        }

        if task_id not in valid_task_ids:
            raise ValueError("Task does not belong to this user.")

        tracking = _read_json_strict(tracking_file, {})
        if not isinstance(tracking, dict):
            raise ValueError("Action tracking data is corrupted.")

        tracking[task_id] = status
        save_json(tracking_file, tracking, allowed_dir=action_dir)

    return True
