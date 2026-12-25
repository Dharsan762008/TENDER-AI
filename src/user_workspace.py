
import re
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent


def get_user_workspace(user_id):
    """Return validated, isolated storage paths for one registered user."""

    user_id = str(user_id).strip()

    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", user_id):
        raise ValueError("Invalid user ID.")

    root = BASE_DIR / "data" / "users" / user_id

    paths = {
        "root": root,
        "upload_dir": root / "uploads" / "raw",
        "processed_dir": root / "uploads" / "processed",
        "clause_dir": root / "uploads" / "processed" / "clauses",
        "analysis_dir": root / "uploads" / "processed" / "analysis",
        "supplier_dir": root / "supplier_profiles",
        "evidence_dir": root / "supplier_profiles" / "evidence",
        "supplier_records_dir": root / "supplier_profiles" / "records",
        "action_plan_dir": root / "action_plans",
    }

    return paths


def initialize_user_workspace(user_id):
    """Create all required directories for a registered user."""

    paths = get_user_workspace(user_id)

    for key, path in paths.items():
        if key != "root":
            path.mkdir(parents=True, exist_ok=True)

    return paths
