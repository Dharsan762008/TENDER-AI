from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from src import user_workspace


BASE_DIR = user_workspace.BASE_DIR

ALLOWED_EVIDENCE_EXTENSIONS = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".docx"}
)
MAX_EVIDENCE_FILE_BYTES = user_workspace.MAX_EVIDENCE_FILE_BYTES


def safe_folder_name(value: Any) -> str:
    """Return a traversal-safe single directory/file stem for a supplier name."""
    raw = str(value or "").strip()
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_-")
    if not name or name.upper() in user_workspace.WINDOWS_RESERVED_NAMES:
        return "unknown_supplier"
    return name[:120]


def get_storage_directories(user_id: Any) -> tuple[Path, Path]:
    """Return isolated, validated supplier storage directories for one user.

    Never falls back to shared or legacy directories.
    """
    workspace = user_workspace.get_user_workspace(user_id)
    return workspace["evidence_dir"], workspace["supplier_records_dir"]


def _resolve_profile_path(supplier_name: Any, user_id: Any) -> tuple[Path, Path]:
    _, profile_records_dir = get_storage_directories(user_id)
    filename = f"{safe_folder_name(supplier_name)}.json"
    profile_path = user_workspace.resolve_path_within(
        profile_records_dir,
        filename,
        must_exist=False,
    )
    return profile_records_dir, profile_path


def _relative_to_base(path: Path) -> str:
    return str(path.resolve().relative_to(user_workspace.BASE_DIR.resolve()))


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


def save_supplier_profile_record(
    profile: dict[str, Any],
    user_id: Any,
    *,
    actor_user_id: Any = None,
) -> Path:
    """Atomically save supplier profile and evidence records inside user workspace."""
    _enforce_ownership(user_id, actor_user_id, "supplier_profile")
    if not isinstance(profile, dict):
        raise ValueError("Supplier profile must be a dictionary.")

    supplier_name = profile.get("supplier", {}).get(
        "company_name", "unknown_supplier"
    )
    profile_records_dir, profile_path = _resolve_profile_path(
        supplier_name, user_id
    )

    with user_workspace.workspace_lock(user_id, "supplier"):
        profile_records_dir.mkdir(parents=True, exist_ok=True)
        return user_workspace.atomic_write_json(
            profile_path,
            profile,
            allowed_dir=profile_records_dir,
        )


def load_supplier_profile_record(
    supplier_name: Any,
    user_id: Any,
    *,
    actor_user_id: Any = None,
) -> dict[str, Any] | None:
    """Load a supplier profile strictly from the owner's workspace."""
    _enforce_ownership(user_id, actor_user_id, "supplier_profile")
    profile_records_dir, profile_path = _resolve_profile_path(
        supplier_name, user_id
    )

    if user_workspace.is_link_or_junction(profile_path):
        raise ValueError("Supplier profile path must not be a symbolic link.")

    if not profile_path.exists():
        return None

    try:
        user_workspace.resolve_path_within(
            profile_records_dir,
            profile_path.name,
            must_exist=True,
        )
        with open(profile_path, "r", encoding="utf-8") as file:
            profile = json.load(file)
    except (json.JSONDecodeError, OSError):
        return None

    if not isinstance(profile, dict):
        return None

    evidence = profile.get("evidence", {})
    if isinstance(evidence, dict):
        for document in evidence.get("rejected_documents", []):
            if isinstance(document, dict) and not document.get("reviewed_at"):
                document["reviewed_at"] = None
                document["review_timestamp_status"] = "NOT_AVAILABLE"

    return profile


def save_uploaded_evidence(
    uploaded_files: list[Any],
    supplier_name: Any,
    user_id: Any,
    *,
    actor_user_id: Any = None,
    max_file_bytes: int = MAX_EVIDENCE_FILE_BYTES,
) -> list[dict[str, Any]]:
    """Save validated evidence with duplicate detection and SHA-256 tracking."""
    _enforce_ownership(user_id, actor_user_id, "supplier_evidence")
    evidence_dir, _ = get_storage_directories(user_id)
    folder_name = safe_folder_name(supplier_name)

    with user_workspace.workspace_lock(user_id, "supplier"):
        evidence_dir.mkdir(parents=True, exist_ok=True)
        supplier_folder = user_workspace.resolve_path_within(
            evidence_dir,
            folder_name,
            must_exist=False,
            allow_dir=True,
        )
        supplier_folder.mkdir(parents=True, exist_ok=True)
        user_workspace.assert_no_link_in_chain(supplier_folder, evidence_dir)

        saved_files: list[dict[str, Any]] = []

        for uploaded_file in uploaded_files:
            safe_name = user_workspace.sanitize_filename(
                getattr(uploaded_file, "name", ""),
                allowed_extensions=ALLOWED_EVIDENCE_EXTENSIONS,
            )

            file_content = uploaded_file.getvalue()
            if not isinstance(file_content, (bytes, bytearray)):
                raise ValueError("Invalid evidence file content.")
            file_bytes = bytes(file_content)

            if not file_bytes:
                raise ValueError(f"Evidence file is empty: {safe_name}")
            if len(file_bytes) > max_file_bytes:
                raise ValueError(
                    f"Evidence file exceeds {max_file_bytes // (1024 * 1024)} MB limit."
                )

            file_hash = hashlib.sha256(file_bytes).hexdigest()

            duplicate_path: Path | None = None
            for existing_file in supplier_folder.iterdir():
                if user_workspace.is_link_or_junction(existing_file):
                    continue
                if existing_file.is_file():
                    existing_hash = user_workspace.compute_file_sha256(existing_file)
                    if existing_hash == file_hash:
                        duplicate_path = existing_file
                        break

            if duplicate_path is not None:
                verified_dup = user_workspace.resolve_path_within(
                    supplier_folder,
                    duplicate_path.name,
                    must_exist=True,
                )
                saved_files.append(
                    {
                        "filename": verified_dup.name,
                        "path": _relative_to_base(verified_dup),
                        "status": "PENDING",
                        "sha256": file_hash,
                    }
                )
                continue

            stem = Path(safe_name).stem
            suffix = Path(safe_name).suffix
            candidate_name = safe_name
            file_path = user_workspace.resolve_path_within(
                supplier_folder,
                candidate_name,
                must_exist=False,
            )
            counter = 1
            while file_path.exists() or user_workspace.is_link_or_junction(file_path):
                candidate_name = f"{stem}_{counter}{suffix}"
                file_path = user_workspace.resolve_path_within(
                    supplier_folder,
                    candidate_name,
                    must_exist=False,
                )
                counter += 1

            written_path = user_workspace.atomic_write_bytes(
                file_path,
                file_bytes,
                allowed_dir=supplier_folder,
            )

            saved_files.append(
                {
                    "filename": written_path.name,
                    "path": _relative_to_base(written_path),
                    "status": "PENDING",
                    "sha256": file_hash,
                }
            )

        return saved_files


def resolve_user_evidence_file(
    document: dict[str, Any],
    user_id: Any,
    *,
    actor_user_id: Any = None,
) -> Path | None:
    """Resolve and validate an evidence document path within the owner's workspace."""
    _enforce_ownership(user_id, actor_user_id, "supplier_evidence")
    if not isinstance(document, dict):
        return None
    raw_path = document.get("path", "")
    if not raw_path:
        return None

    try:
        allowed_dir, _ = get_storage_directories(user_id)
        return user_workspace.resolve_stored_file_within(
            allowed_dir,
            raw_path,
            base_dir=user_workspace.BASE_DIR,
            must_exist=True,
        )
    except (ValueError, FileNotFoundError, OSError):
        return None


def verify_evidence_integrity(
    document: dict[str, Any],
    user_id: Any,
    *,
    actor_user_id: Any = None,
) -> str:
    """Verify evidence integrity and restrict access to the owner's workspace."""
    _enforce_ownership(user_id, actor_user_id, "supplier_evidence")
    evidence_path = resolve_user_evidence_file(document, user_id)
    if evidence_path is None:
        return "FILE_NOT_FOUND"

    stored_hash = document.get("sha256")
    if not stored_hash:
        return "HASH_NOT_AVAILABLE"

    current_hash = user_workspace.compute_file_sha256(evidence_path)
    if current_hash == stored_hash:
        return "INTEGRITY_OK"

    return "INTEGRITY_FAILED"


def check_evidence_expiry(document: dict[str, Any]) -> str:
    """Check whether an evidence document is expired or nearing expiry."""
    expiry_value = document.get("expiry_date")
    if not expiry_value:
        return "EXPIRY_DATE_NOT_AVAILABLE"

    try:
        expiry_date = date.fromisoformat(str(expiry_value))
    except (ValueError, TypeError):
        return "INVALID_EXPIRY_DATE"

    remaining_days = (expiry_date - date.today()).days

    if remaining_days < 0:
        return "EXPIRED"

    if remaining_days <= 30:
        return "EXPIRING_SOON"

    return "VALID"


def check_evidence_renewal(document: dict[str, Any]) -> str:
    """Determine whether an evidence document requires renewal."""
    expiry_status = check_evidence_expiry(document)

    if expiry_status in ["EXPIRED", "EXPIRING_SOON"]:
        return "RENEWAL_REQUIRED"

    if expiry_status == "VALID":
        return "NO_RENEWAL_REQUIRED"

    return "RENEWAL_STATUS_UNKNOWN"


def update_evidence_tracking(
    profile: dict[str, Any],
    saved_files: list[dict[str, Any]],
) -> dict[str, Any]:
    """Add newly uploaded evidence to the pending list."""
    evidence = profile.setdefault("evidence", {})
    pending = evidence.setdefault("pending_documents", [])
    evidence.setdefault("verified_documents", [])

    existing_paths = {
        item.get("path")
        for item in pending
        if isinstance(item, dict)
    }

    for item in saved_files:
        if item["path"] not in existing_paths:
            pending.append(item)
            existing_paths.add(item["path"])

    evidence["verification_status"] = (
        "PENDING" if pending else "NOT_SUBMITTED"
    )
    evidence["verification_notes"] = (
        "Uploaded documents are awaiting manual verification. "
        "Uploads do not confirm document authenticity."
    )

    return profile


def verify_evidence_document(
    profile: dict[str, Any],
    filename: str,
    decision: str,
    reviewer_notes: str = "",
    *,
    user_id: Any = None,
) -> dict[str, Any]:
    """Manually update the verification status of an evidence document."""
    if decision not in ["VERIFIED", "REJECTED"]:
        raise ValueError("Invalid verification decision.")

    evidence = profile.setdefault("evidence", {})
    pending = evidence.setdefault("pending_documents", [])
    verified = evidence.setdefault("verified_documents", [])
    rejected = evidence.setdefault("rejected_documents", [])

    document = next(
        (item for item in pending if item.get("filename") == filename),
        None,
    )

    if document is None:
        raise ValueError("Pending evidence document not found.")

    if user_id is not None:
        if resolve_user_evidence_file(document, user_id) is None:
            raise ValueError("Evidence document does not belong to this user.")

    pending.remove(document)

    document["status"] = decision
    document["reviewer_notes"] = reviewer_notes
    document["reviewed_at"] = datetime.now(timezone.utc).isoformat()

    if decision == "VERIFIED":
        verified.append(document)
    else:
        rejected.append(document)

    if pending:
        evidence["verification_status"] = "PENDING"
    elif rejected:
        evidence["verification_status"] = "REJECTED"
    elif verified:
        evidence["verification_status"] = "VERIFIED"
    else:
        evidence["verification_status"] = "NOT_SUBMITTED"

    evidence["verification_notes"] = (
        "Evidence status updated through manual review."
    )

    return profile


def record_evidence_renewal(
    profile: dict[str, Any],
    previous_filename: str,
    replacement_document: dict[str, Any],
    *,
    user_id: Any = None,
) -> dict[str, Any]:
    """Record a replacement document and preserve its renewal history."""
    if not isinstance(replacement_document, dict):
        raise ValueError("Invalid replacement document.")

    if user_id is not None:
        if resolve_user_evidence_file(replacement_document, user_id) is None:
            raise ValueError("Replacement document does not belong to this user.")

    evidence = profile.setdefault("evidence", {})
    document_groups = [
        evidence.setdefault("pending_documents", []),
        evidence.setdefault("verified_documents", []),
        evidence.setdefault("rejected_documents", []),
    ]

    previous_document = None
    for group in document_groups:
        for document in group:
            if document.get("filename") == previous_filename:
                previous_document = document
                group.remove(document)
                break
        if previous_document is not None:
            break

    if previous_document is None:
        raise ValueError("Previous evidence document not found.")

    renewal_history = evidence.setdefault("renewal_history", [])
    history_record = previous_document.copy()
    history_record["renewed_by"] = replacement_document.get("filename")
    history_record["replacement_sha256"] = replacement_document.get("sha256")
    history_record["replacement_path"] = replacement_document.get("path")
    history_record["renewed_at"] = datetime.now(timezone.utc).isoformat()

    renewal_history.append(history_record)

    replacement_document["status"] = "PENDING"
    replacement_document["replaces"] = previous_filename

    evidence["pending_documents"].append(replacement_document)
    evidence["verification_status"] = "PENDING"

    return profile
