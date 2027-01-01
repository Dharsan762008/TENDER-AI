from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sqlite3
import tempfile
import threading
import time
from typing import Any, Iterator

if os.name == "nt":
    import msvcrt
else:
    import fcntl


BASE_DIR = Path(__file__).resolve().parent.parent

USER_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
LOCK_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

MAX_TENDER_PDF_BYTES = 25 * 1024 * 1024
MAX_EVIDENCE_FILE_BYTES = 10 * 1024 * 1024
HASH_CHUNK_SIZE = 1024 * 1024

_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[tuple[str, str], threading.RLock] = {}


def get_users_root() -> Path:
    """Return the configured root directory containing all user workspaces."""
    return BASE_DIR / "data" / "users"


def get_auth_database_path() -> Path:
    """Return the path to the authentication SQLite database."""
    return BASE_DIR / "data" / "authentication" / "users.db"


def validate_user_id(user_id: Any) -> str:
    """Strictly validate a user ID before constructing any filesystem path."""
    if isinstance(user_id, bool) or user_id is None:
        raise ValueError("Invalid user ID.")

    if isinstance(user_id, int):
        if user_id <= 0:
            raise ValueError("Invalid user ID.")
        normalized = str(user_id)
    elif isinstance(user_id, str):
        if not user_id or user_id != user_id.strip() or "\x00" in user_id:
            raise ValueError("Invalid user ID.")
        normalized = user_id
    else:
        raise ValueError("Invalid user ID.")

    if not USER_ID_PATTERN.fullmatch(normalized):
        raise ValueError("Invalid user ID.")

    if normalized.upper() in WINDOWS_RESERVED_NAMES:
        raise ValueError("Invalid user ID.")

    return normalized


def is_link_or_junction(path: Path) -> bool:
    """Return True if path is a symbolic link, junction, or reparse point."""
    try:
        if path.is_symlink():
            return True
        if hasattr(path, "is_junction") and path.is_junction():
            return True
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return True
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        file_attrs = getattr(st, "st_file_attributes", 0)
        if reparse_flag and (file_attrs & reparse_flag):
            return True
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def assert_no_link_in_chain(path: Path, stop_at: Path) -> None:
    """Reject symlinks, junctions, or reparse points between path and stop_at."""
    current = Path(os.path.normpath(str(path)))
    boundary = Path(os.path.normpath(str(stop_at)))

    while True:
        if is_link_or_junction(current):
            raise ValueError("Symbolic link or junction detected in workspace path.")
        if current == boundary:
            break
        parent = current.parent
        if parent == current:
            break
        current = parent


def _assert_not_file(path: Path, label: str) -> None:
    if path.exists() and not path.is_dir():
        raise ValueError(f"Workspace path collision detected for {label}.")


def get_user_workspace(user_id: Any) -> dict[str, Path]:
    """Return validated, isolated storage paths for one registered user."""
    uid = validate_user_id(user_id)

    users_root_raw = get_users_root()
    if is_link_or_junction(users_root_raw):
        raise ValueError("Users root must not be a symbolic link or junction.")
    _assert_not_file(users_root_raw, "users root")

    users_root = users_root_raw.resolve()
    root_raw = users_root / uid

    if is_link_or_junction(root_raw):
        raise ValueError("User workspace must not be a symbolic link or junction.")
    _assert_not_file(root_raw, "user root")

    root = root_raw.resolve()

    if (
        root == users_root
        or not root.is_relative_to(users_root)
        or root.parent != users_root
        or root.name != uid
    ):
        raise ValueError("Workspace escaped users directory.")

    raw_paths = {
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

    paths: dict[str, Path] = {}
    for key, raw_path in raw_paths.items():
        assert_no_link_in_chain(raw_path, root)
        _assert_not_file(raw_path, key)

        resolved_path = raw_path.resolve()
        if not resolved_path.is_relative_to(root):
            raise ValueError("Workspace path escaped user directory.")
        if key != "root" and resolved_path == root:
            raise ValueError("Workspace subdirectory escaped user directory.")

        paths[key] = resolved_path

    return paths


def initialize_user_workspace(user_id: Any) -> dict[str, Path]:
    """Create all required directories for a registered user safely."""
    paths = get_user_workspace(user_id)
    root = paths["root"]

    if is_link_or_junction(root):
        raise ValueError("User workspace must not be a symbolic link or junction.")

    for key, path in paths.items():
        if key == "root":
            continue
        assert_no_link_in_chain(path, root)
        _assert_not_file(path, key)
        path.mkdir(parents=True, exist_ok=True)
        assert_no_link_in_chain(path, root)

    return paths


def resolve_path_within(
    base_dir: Path,
    child_path: str | Path,
    *,
    must_exist: bool = False,
    allow_dir: bool = False,
    allow_base: bool = False,
) -> Path:
    """Resolve a relative child path strictly within base_dir, blocking links."""
    if is_link_or_junction(base_dir):
        raise ValueError("Base directory must not be a symbolic link or junction.")

    raw_text = str(child_path)
    if not raw_text or "\x00" in raw_text:
        raise ValueError("Invalid path.")

    candidate_rel = Path(raw_text)
    if candidate_rel.is_absolute() or ".." in candidate_rel.parts:
        raise ValueError("Path traversal attempt blocked.")

    base_resolved = base_dir.resolve()
    raw_target = base_resolved / candidate_rel
    assert_no_link_in_chain(raw_target, base_resolved)

    resolved = raw_target.resolve()
    if not resolved.is_relative_to(base_resolved):
        raise ValueError("Path escaped allowed workspace directory.")
    if not allow_base and resolved == base_resolved:
        raise ValueError("Path must refer to a child entry inside the workspace.")

    if must_exist:
        if not resolved.exists():
            raise FileNotFoundError(f"File not found: {resolved.name}")
        if not allow_dir and not resolved.is_file():
            raise ValueError("Target path is not a regular file.")

    return resolved


def resolve_stored_file_within(
    allowed_dir: Path,
    stored_path: str | Path,
    *,
    base_dir: Path | None = None,
    must_exist: bool = True,
) -> Path:
    """Resolve a BASE_DIR-relative stored file path and enforce containment."""
    root_dir = BASE_DIR if base_dir is None else base_dir
    raw_text = str(stored_path or "")
    if not raw_text or "\x00" in raw_text:
        raise ValueError("Invalid stored file path.")

    rel_path = Path(raw_text)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        raise ValueError("Path traversal attempt blocked.")

    if is_link_or_junction(allowed_dir):
        raise ValueError("Allowed directory must not be a symbolic link or junction.")

    root_resolved = root_dir.resolve()
    allowed_resolved = allowed_dir.resolve()
    raw_target = root_resolved / rel_path

    # Check for symlink/junction anywhere between the target and root_resolved.
    assert_no_link_in_chain(raw_target, root_resolved)

    resolved = raw_target.resolve()
    if not resolved.is_relative_to(allowed_resolved) or resolved == allowed_resolved:
        raise ValueError("Stored file path escaped authorized directory.")

    if must_exist:
        if not resolved.exists() or not resolved.is_file():
            raise FileNotFoundError(f"File not found: {resolved.name}")

    return resolved


def sanitize_filename(
    filename: Any,
    *,
    allowed_extensions: set[str] | frozenset[str] | None = None,
    max_length: int = 180,
) -> str:
    """Sanitize an uploaded filename and optionally enforce extension allowlist."""
    if not isinstance(filename, str) or not filename or "\x00" in filename:
        raise ValueError("Invalid filename.")

    basename = re.split(r"[/\\]", filename)[-1].strip()
    if not basename or basename in {".", ".."}:
        raise ValueError("Invalid filename.")

    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", basename).lstrip(".")
    if not safe_name:
        raise ValueError("Invalid filename.")

    stem = Path(safe_name).stem
    suffix = Path(safe_name).suffix.lower()

    if not stem or stem.upper() in WINDOWS_RESERVED_NAMES:
        raise ValueError("Invalid or reserved filename.")

    if allowed_extensions is not None:
        normalized_allowed = {ext.lower() for ext in allowed_extensions}
        if suffix not in normalized_allowed:
            raise ValueError(f"File extension not permitted: {suffix or '(none)'}")

    if len(safe_name) > max_length:
        keep_stem = max(1, max_length - len(suffix))
        safe_name = f"{stem[:keep_stem]}{suffix}"

    return safe_name


def compute_file_sha256(path: Path, chunk_size: int = HASH_CHUNK_SIZE) -> str:
    """Compute SHA-256 digest of a file using streaming reads."""
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while True:
            chunk = file.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _replace_with_retry(src: Path, dst: Path, attempts: int = 8) -> None:
    """Atomically replace dst with src, tolerating brief Windows lock contention."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.02 * (attempt + 1))


def atomic_write_bytes(
    target_path: Path,
    data: bytes,
    *,
    allowed_dir: Path | None = None,
) -> Path:
    """Atomically write bytes to target_path using a same-directory temp file."""
    target_path = Path(target_path)

    if allowed_dir is not None:
        allowed_resolved = allowed_dir.resolve()
        if is_link_or_junction(allowed_dir):
            raise ValueError("Target directory must not be a symbolic link or junction.")
        assert_no_link_in_chain(target_path, allowed_resolved)
        target_resolved = target_path.resolve()
        if not target_resolved.is_relative_to(allowed_resolved) or target_resolved == allowed_resolved:
            raise ValueError("Write target escaped authorized directory.")
        target_path = target_resolved
    elif is_link_or_junction(target_path):
        raise ValueError("Refusing to write to a symbolic link or junction.")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    if is_link_or_junction(target_path.parent):
        raise ValueError("Target parent must not be a symbolic link or junction.")

    fd, tmp_name = tempfile.mkstemp(
        dir=str(target_path.parent),
        prefix=f".{target_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            tmp_file.write(data)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        if is_link_or_junction(target_path):
            raise ValueError("Refusing to overwrite a symbolic link or junction.")
        _replace_with_retry(tmp_path, target_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return target_path


def atomic_write_text(
    target_path: Path,
    text: str,
    *,
    encoding: str = "utf-8",
    allowed_dir: Path | None = None,
) -> Path:
    """Atomically write UTF-8 text to target_path."""
    return atomic_write_bytes(
        target_path,
        text.encode(encoding),
        allowed_dir=allowed_dir,
    )


def atomic_write_json(
    target_path: Path,
    data: Any,
    *,
    allowed_dir: Path | None = None,
    indent: int = 4,
    ensure_ascii: bool = False,
) -> Path:
    """Atomically serialize and write JSON data to target_path."""
    payload = json.dumps(data, indent=indent, ensure_ascii=ensure_ascii)
    return atomic_write_text(
        target_path,
        payload,
        encoding="utf-8",
        allowed_dir=allowed_dir,
    )


def _get_thread_lock(user_root: Path, lock_name: str) -> threading.RLock:
    key = (str(user_root.resolve()), lock_name)
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


@contextmanager
def workspace_lock(
    user_id: Any,
    lock_name: str = "workspace",
    *,
    timeout: float = 30.0,
) -> Iterator[None]:
    """Acquire a thread-safe and cross-process advisory lock for one user."""
    if not isinstance(lock_name, str) or not LOCK_NAME_PATTERN.fullmatch(lock_name):
        raise ValueError("Invalid lock name.")

    paths = initialize_user_workspace(user_id)
    user_root = paths["root"]
    lock_file_path = user_root / f".{lock_name}.lock"

    if is_link_or_junction(lock_file_path):
        raise ValueError("Workspace lock file must not be a symbolic link.")

    thread_lock = _get_thread_lock(user_root, lock_name)
    deadline = time.monotonic() + max(0.1, float(timeout))

    acquired_thread = False
    while not acquired_thread:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out waiting for workspace lock.")
        acquired_thread = thread_lock.acquire(timeout=min(remaining, 0.25))

    lock_file = None
    file_locked = False
    try:
        lock_file = open(lock_file_path, "a+b")
        lock_file.seek(0)
        if lock_file.tell() == 0:
            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()

        while not file_locked:
            try:
                lock_file.seek(0)
                if os.name == "nt":
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                file_locked = True
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for workspace file lock.")
                time.sleep(0.05)

        yield
    finally:
        if file_locked and lock_file is not None:
            try:
                lock_file.seek(0)
                if os.name == "nt":
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        if lock_file is not None:
            try:
                lock_file.close()
            except OSError:
                pass
        thread_lock.release()


def verify_registered_user(
    user_id: Any,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Verify user_id belongs to an existing, email-verified user in SQLite."""
    uid = validate_user_id(user_id)
    database = get_auth_database_path() if db_path is None else Path(db_path)

    if not database.exists():
        raise PermissionError("Authentication database unavailable.")

    if not uid.isdigit():
        raise PermissionError("Authenticated numeric user ID required.")

    try:
        with closing(sqlite3.connect(database)) as connection:
            connection.row_factory = sqlite3.Row
            columns = {
                col[1]
                for col in connection.execute("PRAGMA table_info(users)").fetchall()
            }
            select_active = ", is_active" if "is_active" in columns else ""
            row = connection.execute(
                f"""
                SELECT id, full_name, email, role, email_verified{select_active}
                FROM users
                WHERE id = ?
                """,
                (int(uid),),
            ).fetchone()
    except sqlite3.Error as error:
        raise PermissionError("Unable to verify user identity.") from error

    if row is None or not row["email_verified"]:
        raise PermissionError("Authenticated verified user required.")

    if "is_active" in row.keys() and not row["is_active"]:
        raise PermissionError("User account is deactivated.")

    role = str(row["role"] or "").strip().lower()
    if role not in {"admin", "user"}:
        raise PermissionError("Invalid user role.")

    return {
        "id": str(row["id"]),
        "full_name": row["full_name"],
        "email": row["email"],
        "role": role,
    }


def check_workspace_health(user_id: Any) -> dict[str, Any]:
    """Inspect a user's workspace for missing directories, collisions, or stale temps."""
    issues: list[str] = []
    missing_dirs: list[str] = []
    temp_files: list[str] = []

    try:
        paths = get_user_workspace(user_id)
    except ValueError as error:
        return {
            "healthy": False,
            "issues": [str(error)],
            "missing_dirs": [],
            "temp_file_count": 0,
        }

    root = paths["root"]
    for key, path in paths.items():
        if key == "root":
            continue
        if not path.exists():
            missing_dirs.append(key)
        elif not path.is_dir():
            issues.append(f"{key} is not a directory.")

    if root.exists() and root.is_dir():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            current = Path(dirpath)
            for name in list(dirnames):
                child = current / name
                if is_link_or_junction(child):
                    issues.append(f"Link or junction found: {name}")
                    dirnames.remove(name)
            for name in filenames:
                child = current / name
                if is_link_or_junction(child):
                    issues.append(f"Link or junction file found: {name}")
                elif name.endswith(".tmp"):
                    temp_files.append(str(child.relative_to(root)))

    return {
        "healthy": not issues and not missing_dirs,
        "issues": issues,
        "missing_dirs": missing_dirs,
        "temp_file_count": len(temp_files),
    }


def get_workspace_storage_usage(user_id: Any) -> dict[str, Any]:
    """Compute disk usage statistics for one user workspace without following links."""
    paths = get_user_workspace(user_id)
    root = paths["root"]
    total_bytes = 0
    file_count = 0
    by_section: dict[str, int] = {}

    if not root.exists():
        return {"total_bytes": 0, "file_count": 0, "by_section": {}}

    for key in (
        "upload_dir",
        "processed_dir",
        "evidence_dir",
        "supplier_records_dir",
        "action_plan_dir",
    ):
        by_section[key] = 0

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not is_link_or_junction(current / d)]
        for name in filenames:
            child = current / name
            if is_link_or_junction(child):
                continue
            try:
                size = child.stat().st_size
            except OSError:
                continue
            total_bytes += size
            file_count += 1
            for section_key in by_section:
                if child.is_relative_to(paths[section_key]):
                    by_section[section_key] += size

    return {
        "total_bytes": total_bytes,
        "file_count": file_count,
        "by_section": by_section,
    }


def cleanup_workspace_temp_files(
    user_id: Any,
    *,
    max_age_seconds: float = 3600.0,
) -> int:
    """Remove stale .tmp files inside a user's workspace without touching real data."""
    paths = get_user_workspace(user_id)
    root = paths["root"]
    if not root.exists():
        return 0

    removed = 0
    now = time.time()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not is_link_or_junction(current / d)]
        for name in filenames:
            if not name.endswith(".tmp"):
                continue
            child = current / name
            if is_link_or_junction(child):
                continue
            try:
                age = now - child.stat().st_mtime
                if age >= max_age_seconds:
                    child.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
    return removed
