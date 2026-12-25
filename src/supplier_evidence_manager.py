
import hashlib
import json
import re
from datetime import datetime, timezone, date
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent

LEGACY_EVIDENCE_DIR = (
    BASE_DIR / "data" / "supplier_profiles" / "evidence"
)
LEGACY_PROFILE_RECORDS_DIR = (
    BASE_DIR / "data" / "supplier_profiles" / "records"
)


def safe_folder_name(value):
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(value).strip())
    return name.strip("_") or "unknown_supplier"


def get_storage_directories(user_id=None):
    """Return isolated storage directories for a registered user."""

    if user_id is None:
        return LEGACY_EVIDENCE_DIR, LEGACY_PROFILE_RECORDS_DIR

    user_id = str(user_id).strip()

    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", user_id):
        raise ValueError("Invalid user ID.")

    user_root = BASE_DIR / "data" / "users" / user_id

    evidence_dir = user_root / "supplier_profiles" / "evidence"
    records_dir = user_root / "supplier_profiles" / "records"

    return evidence_dir, records_dir


def save_supplier_profile_record(profile, user_id=None):
    """Save supplier profile and evidence verification records."""

    supplier_name = profile.get(
        "supplier", {}
    ).get("company_name", "unknown_supplier")

    _, profile_records_dir = get_storage_directories(user_id)

    profile_records_dir.mkdir(parents=True, exist_ok=True)

    profile_path = profile_records_dir / (
        f"{safe_folder_name(supplier_name)}.json"
    )

    with open(profile_path, "w", encoding="utf-8") as file:
        json.dump(profile, file, indent=4)

    return profile_path


def load_supplier_profile_record(supplier_name, user_id=None):
    """Load a supplier profile from the correct user's workspace."""

    _, profile_records_dir = get_storage_directories(user_id)

    profile_path = profile_records_dir / (
        f"{safe_folder_name(supplier_name)}.json"
    )

    if not profile_path.exists():
        return None

    with open(profile_path, "r", encoding="utf-8") as file:
        profile = json.load(file)

    evidence = profile.get("evidence", {})

    for document in evidence.get("rejected_documents", []):
        if not document.get("reviewed_at"):
            document["reviewed_at"] = None
            document["review_timestamp_status"] = "NOT_AVAILABLE"

    return profile


def save_uploaded_evidence(uploaded_files, supplier_name, user_id=None):
    """Save evidence with duplicate detection and SHA-256 tracking."""

    evidence_dir, _ = get_storage_directories(user_id)

    supplier_folder = evidence_dir / safe_folder_name(supplier_name)
    supplier_folder.mkdir(parents=True, exist_ok=True)

    saved_files = []

    for uploaded_file in uploaded_files:
        file_content = uploaded_file.getvalue()
        file_hash = hashlib.sha256(file_content).hexdigest()

        duplicate_path = None

        for existing_file in supplier_folder.iterdir():
            if existing_file.is_file():
                existing_hash = hashlib.sha256(
                    existing_file.read_bytes()
                ).hexdigest()

                if existing_hash == file_hash:
                    duplicate_path = existing_file
                    break

        if duplicate_path:
            saved_files.append({
                "filename": duplicate_path.name,
                "path": str(duplicate_path.relative_to(BASE_DIR)),
                "status": "PENDING",
                "sha256": file_hash
            })
            continue

        original_name = Path(uploaded_file.name).name

        safe_name = re.sub(
            r"[^A-Za-z0-9._-]", "_", original_name
        )

        file_path = supplier_folder / safe_name
        counter = 1

        while file_path.exists():
            file_path = supplier_folder / (
                f"{Path(safe_name).stem}_{counter}"
                f"{Path(safe_name).suffix}"
            )
            counter += 1

        file_path.write_bytes(file_content)

        saved_files.append({
            "filename": file_path.name,
            "path": str(file_path.relative_to(BASE_DIR)),
            "status": "PENDING",
            "sha256": file_hash
        })

    return saved_files


def verify_evidence_integrity(document):
    """Verify evidence integrity using its stored SHA-256 hash."""

    relative_path = Path(document.get("path", ""))

    if relative_path.is_absolute() or ".." in relative_path.parts:
        return "FILE_NOT_FOUND"

    evidence_path = BASE_DIR / relative_path

    if not evidence_path.exists() or not evidence_path.is_file():
        return "FILE_NOT_FOUND"

    stored_hash = document.get("sha256")

    if not stored_hash:
        return "HASH_NOT_AVAILABLE"

    current_hash = hashlib.sha256(
        evidence_path.read_bytes()
    ).hexdigest()

    if current_hash == stored_hash:
        return "INTEGRITY_OK"

    return "INTEGRITY_FAILED"


def check_evidence_expiry(document):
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


def check_evidence_renewal(document):
    """Determine whether an evidence document requires renewal."""

    expiry_status = check_evidence_expiry(document)

    if expiry_status in ["EXPIRED", "EXPIRING_SOON"]:
        return "RENEWAL_REQUIRED"

    if expiry_status == "VALID":
        return "NO_RENEWAL_REQUIRED"

    return "RENEWAL_STATUS_UNKNOWN"


def update_evidence_tracking(profile, saved_files):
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
    profile,
    filename,
    decision,
    reviewer_notes=""
):
    """Manually update the verification status of an evidence document."""

    if decision not in ["VERIFIED", "REJECTED"]:
        raise ValueError("Invalid verification decision.")

    evidence = profile.setdefault("evidence", {})

    pending = evidence.setdefault("pending_documents", [])
    verified = evidence.setdefault("verified_documents", [])
    rejected = evidence.setdefault("rejected_documents", [])

    document = next(
        (
            item for item in pending
            if item.get("filename") == filename
        ),
        None
    )

    if document is None:
        raise ValueError("Pending evidence document not found.")

    pending.remove(document)

    document["status"] = decision
    document["reviewer_notes"] = reviewer_notes

    document["reviewed_at"] = datetime.now(
        timezone.utc
    ).isoformat()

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
    profile,
    previous_filename,
    replacement_document
):
    """Record a replacement document and preserve its renewal history."""

    evidence = profile.setdefault("evidence", {})

    document_groups = [
        evidence.setdefault("pending_documents", []),
        evidence.setdefault("verified_documents", []),
        evidence.setdefault("rejected_documents", [])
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
    history_record["renewed_at"] = datetime.now(
        timezone.utc
    ).isoformat()

    renewal_history.append(history_record)

    replacement_document["status"] = "PENDING"
    replacement_document["replaces"] = previous_filename

    evidence["pending_documents"].append(replacement_document)
    evidence["verification_status"] = "PENDING"

    return profile
