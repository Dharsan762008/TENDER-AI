from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid


GENESIS_HASH = "0" * 64

VALID_ACTION_RESULTS = frozenset({"SUCCESS", "DENIED", "FAILED", "INFO"})

SENSITIVE_KEY_MARKERS = (
    "password",
    "passwd",
    "token",
    "secret",
    "hash",
    "salt",
    "reset",
    "verify",
    "cookie",
    "credential",
    "authorization",
    "api_key",
    "apikey",
    "session_key",
    "app_password",
)

CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _sanitize_text(value: Any, max_len: int = 500) -> str:
    text = CONTROL_CHARS_RE.sub(" ", str(value))
    return text[:max_len]


def sanitize_metadata(metadata: Any, _depth: int = 0) -> Any:
    """Recursively strip sensitive keys and bound values before audit storage."""
    if _depth > 4:
        return "[TRUNCATED]"

    if metadata is None or isinstance(metadata, (bool, int, float)):
        return metadata

    if isinstance(metadata, str):
        return _sanitize_text(metadata, 300)

    if isinstance(metadata, dict):
        cleaned: dict[str, Any] = {}
        for key, value in metadata.items():
            key_text = _sanitize_text(key, 80)
            key_lower = key_text.lower()
            if any(marker in key_lower for marker in SENSITIVE_KEY_MARKERS):
                cleaned[key_text] = "[REDACTED]"
            else:
                cleaned[key_text] = sanitize_metadata(value, _depth + 1)
        return cleaned

    if isinstance(metadata, (list, tuple)):
        return [sanitize_metadata(item, _depth + 1) for item in metadata[:50]]

    return _sanitize_text(metadata, 200)


def _compute_entry_hash(
    *,
    event_id: str,
    timestamp_utc: str,
    actor_user_id: str | None,
    event_type: str,
    target_user_id: str | None,
    action_result: str,
    metadata_json: str,
    prev_hash: str,
) -> str:
    payload = json.dumps(
        [
            event_id,
            timestamp_utc,
            actor_user_id,
            event_type,
            target_user_id,
            action_result,
            metadata_json,
            prev_hash,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def init_audit_log(db_path: Path) -> None:
    """Create the append-only security audit log table and immutability triggers."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(db_path)) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS security_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                timestamp_utc TEXT NOT NULL,
                actor_user_id TEXT,
                event_type TEXT NOT NULL,
                target_user_id TEXT,
                action_result TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            )
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_audit_timestamp
            ON security_audit_log (timestamp_utc)
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_audit_event_type
            ON security_audit_log (event_type)
            """
        )

        connection.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
            BEFORE UPDATE ON security_audit_log
            BEGIN
                SELECT RAISE(ABORT, 'Security audit log records are immutable.');
            END
            """
        )

        connection.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
            BEFORE DELETE ON security_audit_log
            BEGIN
                SELECT RAISE(ABORT, 'Security audit log records are immutable.');
            END
            """
        )

        connection.commit()


def log_security_event(
    event_type: str,
    action_result: str,
    *,
    db_path: Path,
    actor_user_id: Any = None,
    target_user_id: Any = None,
    metadata: dict[str, Any] | None = None,
) -> str | None:
    """Append a tamper-evident security event; fail safely without breaking auth flows."""
    event_type_clean = _sanitize_text(event_type, 64).strip().upper()
    result_clean = _sanitize_text(action_result, 16).strip().upper()
    if result_clean not in VALID_ACTION_RESULTS:
        result_clean = "INFO"

    actor_clean = (
        None if actor_user_id is None else _sanitize_text(actor_user_id, 64)
    )
    target_clean = (
        None if target_user_id is None else _sanitize_text(target_user_id, 64)
    )

    safe_meta = sanitize_metadata(metadata if isinstance(metadata, dict) else {})
    metadata_json = json.dumps(
        safe_meta, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )

    event_id = str(uuid.uuid4())
    timestamp_utc = datetime.now(timezone.utc).isoformat()

    try:
        init_audit_log(db_path)

        with closing(sqlite3.connect(db_path, timeout=10.0)) as connection:
            connection.execute("BEGIN IMMEDIATE")

            last_row = connection.execute(
                """
                SELECT entry_hash
                FROM security_audit_log
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()

            prev_hash = last_row[0] if last_row else GENESIS_HASH

            entry_hash = _compute_entry_hash(
                event_id=event_id,
                timestamp_utc=timestamp_utc,
                actor_user_id=actor_clean,
                event_type=event_type_clean,
                target_user_id=target_clean,
                action_result=result_clean,
                metadata_json=metadata_json,
                prev_hash=prev_hash,
            )

            connection.execute(
                """
                INSERT INTO security_audit_log (
                    event_id,
                    timestamp_utc,
                    actor_user_id,
                    event_type,
                    target_user_id,
                    action_result,
                    metadata_json,
                    prev_hash,
                    entry_hash
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    timestamp_utc,
                    actor_clean,
                    event_type_clean,
                    target_clean,
                    result_clean,
                    metadata_json,
                    prev_hash,
                    entry_hash,
                ),
            )
            connection.commit()

        return event_id
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return None


def fetch_audit_events(
    db_path: Path,
    *,
    limit: int = 200,
    event_type: str | None = None,
    action_result: str | None = None,
) -> list[dict[str, Any]]:
    """Read audit log records (must only be called behind admin authorization)."""
    bounded_limit = max(1, min(int(limit), 1000))
    init_audit_log(db_path)

    clauses: list[str] = []
    params: list[Any] = []

    if event_type:
        clauses.append("event_type = ?")
        params.append(str(event_type).strip().upper())

    if action_result:
        clauses.append("action_result = ?")
        params.append(str(action_result).strip().upper())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(bounded_limit)

    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            f"""
            SELECT event_id, timestamp_utc, actor_user_id, event_type,
                   target_user_id, action_result, metadata_json,
                   prev_hash, entry_hash
            FROM security_audit_log
            {where_sql}
            ORDER BY id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    events: list[dict[str, Any]] = []
    for row in rows:
        try:
            meta = json.loads(row["metadata_json"])
        except (json.JSONDecodeError, TypeError):
            meta = {}
        events.append(
            {
                "event_id": row["event_id"],
                "timestamp_utc": row["timestamp_utc"],
                "actor_user_id": row["actor_user_id"],
                "event_type": row["event_type"],
                "target_user_id": row["target_user_id"],
                "action_result": row["action_result"],
                "metadata": meta,
                "prev_hash": row["prev_hash"],
                "entry_hash": row["entry_hash"],
            }
        )
    return events


def verify_audit_log_integrity(db_path: Path) -> dict[str, Any]:
    """Verify the SHA-256 hash chain across all audit log entries."""
    init_audit_log(db_path)

    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT event_id, timestamp_utc, actor_user_id, event_type,
                   target_user_id, action_result, metadata_json,
                   prev_hash, entry_hash
            FROM security_audit_log
            ORDER BY id ASC
            """
        ).fetchall()

    expected_prev = GENESIS_HASH
    tampered_ids: list[str] = []

    for row in rows:
        recomputed = _compute_entry_hash(
            event_id=row["event_id"],
            timestamp_utc=row["timestamp_utc"],
            actor_user_id=row["actor_user_id"],
            event_type=row["event_type"],
            target_user_id=row["target_user_id"],
            action_result=row["action_result"],
            metadata_json=row["metadata_json"],
            prev_hash=row["prev_hash"],
        )

        if row["prev_hash"] != expected_prev or row["entry_hash"] != recomputed:
            tampered_ids.append(row["event_id"])

        expected_prev = row["entry_hash"]

    return {
        "valid": len(tampered_ids) == 0,
        "total_events": len(rows),
        "tampered_event_ids": tampered_ids,
    }
