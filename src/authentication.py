
from contextlib import closing
from pathlib import Path
import sqlite3
import hashlib
import os
import hmac
import secrets
import re
import textwrap
from datetime import datetime, timedelta, timezone
from src.email_service import send_email
from src import security_audit

import streamlit as st


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

AUTH_DIR = BASE_DIR / "data" / "authentication"
DATABASE_PATH = AUTH_DIR / "users.db"

PBKDF2_ITERATIONS = 600_000
ADMIN_EMAIL = "dharsansaravanan2008@gmail.com"

# Centralized RBAC definitions (deny by default).
ROLE_ADMIN = "admin"
ROLE_USER = "user"
VALID_ROLES = frozenset({ROLE_ADMIN, ROLE_USER})

PERMISSION_MATRIX = {
    "dashboard": frozenset({ROLE_ADMIN, ROLE_USER}),
    "upload_compare": frozenset({ROLE_ADMIN, ROLE_USER}),
    "tender_analysis": frozenset({ROLE_ADMIN, ROLE_USER}),
    "supplier_impact": frozenset({ROLE_ADMIN, ROLE_USER}),
    "ai_intelligence_reports": frozenset({ROLE_ADMIN, ROLE_USER}),
    "supplier_digital_twin": frozenset({ROLE_ADMIN}),
    "shared_action_planner": frozenset({ROLE_ADMIN}),
    "my_action_planner": frozenset({ROLE_ADMIN, ROLE_USER}),
    "user_management": frozenset({ROLE_ADMIN}),
    "role_management": frozenset({ROLE_ADMIN}),
    "security_audit": frozenset({ROLE_ADMIN}),
    "about_project": frozenset({ROLE_ADMIN, ROLE_USER}),
}

PAGE_PERMISSIONS = {
    "Dashboard": "dashboard",
    "Upload & Compare": "upload_compare",
    "Tender Analysis": "tender_analysis",
    "Supplier Impact": "supplier_impact",
    "AI Intelligence Dashboard": "ai_intelligence_reports",
    "AI Intelligence Reports": "ai_intelligence_reports",
    "Predictive & Explainable Intelligence": "supplier_digital_twin",
    "Smart Action Planner": "shared_action_planner",
    "My Action Planner": "my_action_planner",
    "User Management": "user_management",
    "Security Audit Dashboard": "security_audit",
    "About Project": "about_project",
}

SENSITIVE_SESSION_KEYS = (
    "authenticated",
    "current_user",
    "session_token",
    "session_user_id",
    "last_activity",
    "digital_twin_cache_owner",
    "digital_twin_evaluation",
    "digital_twin_tender_impact",
    "digital_twin_supplier_profile",
    "digital_twin_improvements",
    "digital_twin_selected_tender",
    "confirm_replace_tender_pair",
)


def _parse_user_id(user_id):
    """Strictly parse a positive integer database user ID."""
    if isinstance(user_id, bool) or user_id is None:
        return None
    if isinstance(user_id, int):
        return user_id if user_id > 0 else None
    if isinstance(user_id, str):
        raw = user_id.strip()
        if raw.isdigit() and raw == user_id:
            parsed = int(raw)
            return parsed if parsed > 0 else None
    return None


def _hash_session_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _log_event(
    event_type,
    action_result,
    *,
    actor_user_id=None,
    target_user_id=None,
    metadata=None,
):
    return security_audit.log_security_event(
        event_type,
        action_result,
        db_path=DATABASE_PATH,
        actor_user_id=actor_user_id,
        target_user_id=target_user_id,
        metadata=metadata,
    )


def _normalize_role(role):
    if not isinstance(role, str):
        return None
    cleaned = role.strip().lower()
    return cleaned if cleaned in VALID_ROLES else None


# ============================================================
# DATABASE INITIALIZATION
# ============================================================



def init_auth_database():

    AUTH_DIR.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:

        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                created_at TEXT NOT NULL,
                email_verified INTEGER NOT NULL DEFAULT 0,
                verification_token_hash TEXT,
                verification_expires_at TEXT
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS login_attempts (
                email TEXT PRIMARY KEY,
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                first_failed_at TEXT,
                locked_until TEXT
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS user_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                role_snapshot TEXT NOT NULL,
                session_version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                last_activity_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                revoked_reason TEXT
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id
            ON user_sessions (user_id)
        """)

        existing_columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(users)"
            ).fetchall()
        }

        new_columns = {
            "email_verified": "INTEGER NOT NULL DEFAULT 0",
            "verification_token_hash": "TEXT",
            "verification_expires_at": "TEXT",
            "password_reset_token_hash": "TEXT",
            "password_reset_expires_at": "TEXT",
            "role": "TEXT NOT NULL DEFAULT 'user'",
            "is_active": "INTEGER NOT NULL DEFAULT 1",
            "session_version": "INTEGER NOT NULL DEFAULT 1",
        }

        role_just_added = "role" not in existing_columns

        for column, definition in new_columns.items():

            if column not in existing_columns:
                connection.execute(
                    f"ALTER TABLE users ADD COLUMN {column} {definition}"
                )

        # Normalize only invalid/missing roles without clobbering intentional admin promotions/demotions.
        connection.execute("""
            UPDATE users
            SET role = 'user'
            WHERE role IS NULL OR LOWER(TRIM(role)) NOT IN ('admin', 'user')
        """)

        # Bootstrap configured admin account only on initial role creation or if zero active verified admins exist.
        active_admin_count = connection.execute("""
            SELECT COUNT(*)
            FROM users
            WHERE role = 'admin'
              AND email_verified = 1
              AND is_active = 1
        """).fetchone()[0]

        if role_just_added or active_admin_count == 0:
            connection.execute("""
                UPDATE users
                SET role = 'admin'
                WHERE LOWER(TRIM(email)) = ?
                  AND email_verified = 1
                  AND is_active = 1
            """, (ADMIN_EMAIL.lower(),))

        connection.commit()

    security_audit.init_audit_log(DATABASE_PATH)




# ============================================================
# PASSWORD SECURITY
# ============================================================

def hash_password(password, salt=None):

    if salt is None:
        salt = secrets.token_bytes(32)

    password_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS
    )

    return password_hash.hex(), salt.hex()


def verify_password(password, stored_hash, stored_salt):

    try:

        salt = bytes.fromhex(stored_salt)

        calculated_hash, _ = hash_password(
            password,
            salt
        )

        return hmac.compare_digest(
            calculated_hash,
            stored_hash
        )

    except (ValueError, TypeError):
        return False


# ============================================================
# EMAIL VERIFICATION
# ============================================================

VERIFICATION_TOKEN_MINUTES = 30


def create_verification_token():

    token = secrets.token_urlsafe(32)

    token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()

    expires_at = (
        datetime.now(timezone.utc)
        + timedelta(minutes=VERIFICATION_TOKEN_MINUTES)
    ).isoformat()

    return token, token_hash, expires_at


def send_verification_email(email, full_name, token):

    base_url = os.environ.get(
        "TENDER_AI_BASE_URL",
        "http://localhost:8501"
    ).rstrip("/")

    verification_url = (
        base_url
        + "/?verify="
        + token
    )

    body = f"""
Hello {full_name},

Welcome to TENDER AI.

Please verify your email address using this link:

{verification_url}

This verification link expires in 30 minutes.

If you did not create this account, ignore this email.

TENDER AI Security Team
"""

    return send_email(
        email,
        "TENDER AI - Verify Your Email",
        body
    )



def verify_email_token(token):

    if not token or len(token) > 200:
        return False, "Invalid or expired verification link."

    token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()

    now = datetime.now(timezone.utc)

    try:
        with sqlite3.connect(DATABASE_PATH) as connection:

            connection.row_factory = sqlite3.Row

            connection.execute("BEGIN IMMEDIATE")

            user = connection.execute("""
                SELECT id, verification_expires_at
                FROM users
                WHERE verification_token_hash = ?
                  AND email_verified = 0
            """, (token_hash,)).fetchone()

            if user is None:
                return False, "Invalid or expired verification link."

            expires_at = datetime.fromisoformat(
                user["verification_expires_at"]
            )

            if expires_at.tzinfo is None:
                return False, "Invalid or expired verification link."

            if expires_at <= now:
                return False, "Invalid or expired verification link."

            cursor = connection.execute("""
                UPDATE users
                SET email_verified = 1,
                    verification_token_hash = NULL,
                    verification_expires_at = NULL
                WHERE id = ?
                  AND verification_token_hash = ?
                  AND email_verified = 0
            """, (user["id"], token_hash))

            if cursor.rowcount != 1:
                return False, "Invalid or expired verification link."

            connection.commit()

        return True, "Email verified successfully."

    except (ValueError, TypeError, sqlite3.Error):
        return False, "Invalid or expired verification link."


# ============================================================
# PASSWORD RESET TOKEN
# ============================================================

PASSWORD_RESET_MINUTES = 30


def create_password_reset_token():

    token = secrets.token_urlsafe(32)

    token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()

    expires_at = (
        datetime.now(timezone.utc)
        + timedelta(minutes=PASSWORD_RESET_MINUTES)
    ).isoformat()

    return token, token_hash, expires_at

def send_password_reset_email(email, full_name, token):

    base_url = os.environ.get(
        "TENDER_AI_BASE_URL",
        "http://localhost:8501"
    ).rstrip("/")

    reset_url = (
        base_url
        + "/?reset="
        + token
    )

    body = f"""
Hello {full_name},

We received a request to reset your TENDER AI password.

Use the following link to reset your password:

{reset_url}

This link expires in 30 minutes and can only be used once.

If you did not request this reset, ignore this email.

TENDER AI Security Team
"""

    return send_email(
        email,
        "TENDER AI - Password Reset",
        body
    )


def request_password_reset(email):

    email = email.strip().lower()

    if not email:
        return False, "Enter your email address."

    generic_message = (
        "If an eligible account exists, "
        "a password reset link will be sent."
    )

    now = datetime.now(timezone.utc)

    try:
        with sqlite3.connect(DATABASE_PATH) as connection:

            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")

            # Persistent reset-request cooldown table
            connection.execute("""
                CREATE TABLE IF NOT EXISTS password_reset_requests (
                    email TEXT PRIMARY KEY,
                    last_requested_at TEXT NOT NULL
                )
            """)

            previous = connection.execute("""
                SELECT last_requested_at
                FROM password_reset_requests
                WHERE email = ?
            """, (email,)).fetchone()

            if previous:

                previous_time = datetime.fromisoformat(
                    previous["last_requested_at"]
                )

                if now - previous_time < timedelta(minutes=2):
                    return True, generic_message

            # Record request before sending email
            connection.execute("""
                INSERT INTO password_reset_requests (
                    email,
                    last_requested_at
                )
                VALUES (?, ?)
                ON CONFLICT(email)
                DO UPDATE SET
                    last_requested_at = excluded.last_requested_at
            """, (email, now.isoformat()))

            user = connection.execute("""
                SELECT id, full_name, email, email_verified
                FROM users
                WHERE email = ?
            """, (email,)).fetchone()

            if user is None or not user["email_verified"]:
                return True, generic_message

            token, token_hash, expires_at = (
                create_password_reset_token()
            )

            connection.execute("""
                UPDATE users
                SET password_reset_token_hash = ?,
                    password_reset_expires_at = ?
                WHERE id = ?
            """, (
                token_hash,
                expires_at,
                user["id"]
            ))

            connection.commit()

        success, message = send_password_reset_email(
            user["email"],
            user["full_name"],
            token
        )

        if not success:

            with sqlite3.connect(DATABASE_PATH) as connection:
                connection.execute("""
                    UPDATE users
                    SET password_reset_token_hash = NULL,
                        password_reset_expires_at = NULL
                    WHERE id = ?
                      AND password_reset_token_hash = ?
                """, (user["id"], token_hash))

                connection.commit()

            return False, message

        return True, generic_message

    except (sqlite3.Error, ValueError):
        return False, "Unable to process the password-reset request."




# ============================================================
# USER REGISTRATION
# ============================================================


def register_user(full_name, email, password):

    if not isinstance(full_name, str):
        return False, "Enter your full name."

    if not isinstance(email, str):
        return False, "Enter a valid email address."

    if not isinstance(password, str):
        return False, "Password must contain at least 10 characters."

    full_name = full_name.strip()
    email = email.strip().lower()

    if not full_name:
        return False, "Enter your full name."

    if len(full_name) > 100:
        return False, "Name must be 100 characters or fewer."

    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return False, "Enter a valid email address."

    if len(email) > 254:
        return False, "Email address is too long."

    if len(password) < 10:
        return False, "Password must contain at least 10 characters."

    if len(password) > 128:
        return False, "Password must not exceed 128 characters."

    password_hash, password_salt = hash_password(password)

    created_at = datetime.now(timezone.utc).isoformat()
    token, token_hash, expires_at = create_verification_token()

    try:
        with sqlite3.connect(DATABASE_PATH) as connection:
            cursor = connection.execute("""
                INSERT INTO users (
                    full_name,
                    email,
                    password_hash,
                    password_salt,
                    created_at,
                    email_verified,
                    verification_token_hash,
                    verification_expires_at
                )
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
            """, (
                full_name,
                email,
                password_hash,
                password_salt,
                created_at,
                token_hash,
                expires_at
            ))

            user_id = cursor.lastrowid
            connection.commit()

    except sqlite3.IntegrityError:
        return False, "An account with this email already exists."
    except sqlite3.Error:
        return False, "Unable to create the account."

    success, message = send_verification_email(
        email,
        full_name,
        token
    )

    if not success:
        with sqlite3.connect(DATABASE_PATH) as connection:
            connection.execute(
                "DELETE FROM users WHERE id = ? AND email_verified = 0",
                (user_id,)
            )
            connection.commit()

        return False, message

    return True, "Account created. Check your email to verify your account."


def reset_user_password(token, new_password):

    if not token or len(token) > 200:
        return False, "Invalid or expired reset link."

    if len(new_password) < 10:
        return False, "Password must contain at least 10 characters."

    if len(new_password) > 128:
        return False, "Password must not exceed 128 characters."

    token_hash = hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()

    now = datetime.now(timezone.utc)

    try:

        with sqlite3.connect(DATABASE_PATH) as connection:

            connection.row_factory = sqlite3.Row

            connection.execute("BEGIN IMMEDIATE")

            user = connection.execute("""
                SELECT id, email, password_reset_expires_at
                FROM users
                WHERE password_reset_token_hash = ?
            """, (token_hash,)).fetchone()

            if user is None:
                return False, "Invalid or expired reset link."

            expires_at = datetime.fromisoformat(
                user["password_reset_expires_at"]
            )

            if expires_at.tzinfo is None:
                return False, "Invalid or expired reset link."

            if expires_at <= now:
                return False, "Invalid or expired reset link."

            password_hash, password_salt = hash_password(
                new_password
            )

            cursor = connection.execute("""
                UPDATE users
                SET password_hash = ?,
                    password_salt = ?,
                    password_reset_token_hash = NULL,
                    password_reset_expires_at = NULL
                WHERE id = ?
                  AND password_reset_token_hash = ?
            """, (
                password_hash,
                password_salt,
                user["id"],
                token_hash
            ))

            if cursor.rowcount != 1:
                return False, "Invalid or expired reset link."

            connection.commit()

        reset_login_attempts(user["email"])
        revoke_all_user_sessions(
            user["id"],
            reason="PASSWORD_RESET",
            actor_user_id=user["id"],
        )
        _log_event(
            "PASSWORD_RESET",
            "SUCCESS",
            actor_user_id=user["id"],
            target_user_id=user["id"],
        )

        return True, "Password reset successfully. You can now log in."

    except (ValueError, TypeError, sqlite3.Error):
        return False, "Invalid or expired reset link."


# ============================================================
# LOGIN RATE LIMITING
# ============================================================

MAX_LOGIN_ATTEMPTS = 5
LOGIN_WINDOW_MINUTES = 15
LOGIN_LOCKOUT_MINUTES = 15
SESSION_TIMEOUT_MINUTES = 30


def is_login_locked(email):

    now = datetime.now(timezone.utc)

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:

        row = connection.execute("""
            SELECT failed_attempts, first_failed_at, locked_until
            FROM login_attempts
            WHERE email = ?
        """, (email,)).fetchone()

        if row is None:
            return False

        failed_attempts, first_failed_at, locked_until = row

        if locked_until:

            lock_time = datetime.fromisoformat(locked_until)

            if now < lock_time:
                return True

        if first_failed_at:

            first_time = datetime.fromisoformat(first_failed_at)

            if now - first_time >= timedelta(
                minutes=LOGIN_WINDOW_MINUTES
            ):

                connection.execute("""
                    DELETE FROM login_attempts
                    WHERE email = ?
                """, (email,))

                connection.commit()

                return False

        return False


def record_failed_login(email):

    now = datetime.now(timezone.utc)
    now_text = now.isoformat()

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:

        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute("""
            SELECT failed_attempts, first_failed_at, locked_until
            FROM login_attempts
            WHERE email = ?
        """, (email,)).fetchone()

        if row is None:

            connection.execute("""
                INSERT INTO login_attempts (
                    email,
                    failed_attempts,
                    first_failed_at
                )
                VALUES (?, 1, ?)
            """, (email, now_text))

        else:

            attempts, first_failed_at, locked_until = row

            first_time = datetime.fromisoformat(first_failed_at)

            if (
                now - first_time >= timedelta(
                    minutes=LOGIN_WINDOW_MINUTES
                )
                or (
                    locked_until
                    and now >= datetime.fromisoformat(locked_until)
                )
            ):

                attempts = 1
                first_failed_at = now_text
                locked_until = None

            else:
                attempts += 1

            if attempts >= MAX_LOGIN_ATTEMPTS:

                locked_until = (
                    now + timedelta(
                        minutes=LOGIN_LOCKOUT_MINUTES
                    )
                ).isoformat()

            connection.execute("""
                UPDATE login_attempts
                SET failed_attempts = ?,
                    first_failed_at = ?,
                    locked_until = ?
                WHERE email = ?
            """, (
                attempts,
                first_failed_at,
                locked_until,
                email
            ))

        connection.commit()

def reset_login_attempts(email):

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:

        connection.execute("""
            DELETE FROM login_attempts
            WHERE email = ?
        """, (email,))

        connection.commit()


# ============================================================
# USER LOGIN
# ============================================================


def authenticate_user(email, password):

    if not isinstance(email, str) or not isinstance(password, str):
        _log_event("LOGIN_FAILED", "DENIED", metadata={"reason": "invalid_input"})
        return None

    email = email.strip().lower()

    if is_login_locked(email):
        _log_event(
            "LOGIN_FAILED",
            "DENIED",
            metadata={"reason": "account_locked", "email": email},
        )
        return None

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:

        connection.row_factory = sqlite3.Row

        user = connection.execute("""
            SELECT *
            FROM users
            WHERE email = ?
        """, (email,)).fetchone()

    if user is None:
        record_failed_login(email)
        _log_event(
            "LOGIN_FAILED",
            "FAILED",
            metadata={"reason": "invalid_credentials", "email": email},
        )
        return None

    if not verify_password(
        password,
        user["password_hash"],
        user["password_salt"]
    ):
        record_failed_login(email)
        _log_event(
            "LOGIN_FAILED",
            "FAILED",
            target_user_id=user["id"],
            metadata={"reason": "invalid_credentials"},
        )
        return None

    if not user["email_verified"]:
        _log_event(
            "LOGIN_FAILED",
            "DENIED",
            target_user_id=user["id"],
            metadata={"reason": "email_not_verified"},
        )
        return None

    keys = user.keys()
    is_active = bool(user["is_active"]) if "is_active" in keys else True
    if not is_active:
        _log_event(
            "LOGIN_FAILED",
            "DENIED",
            target_user_id=user["id"],
            metadata={"reason": "account_deactivated"},
        )
        return None

    role = _normalize_role(user["role"])
    if role is None:
        _log_event(
            "LOGIN_FAILED",
            "DENIED",
            target_user_id=user["id"],
            metadata={"reason": "invalid_role"},
        )
        return None

    session_version = (
        int(user["session_version"]) if "session_version" in keys else 1
    )

    reset_login_attempts(email)
    _log_event(
        "LOGIN_SUCCESS",
        "SUCCESS",
        actor_user_id=user["id"],
        target_user_id=user["id"],
        metadata={"role": role},
    )

    return {
        "id": user["id"],
        "full_name": user["full_name"],
        "email": user["email"],
        "role": role,
        "is_active": True,
        "session_version": session_version,
    }


def get_authenticated_user(user_id):
    """Fetch fresh, verified, active user identity and role from SQLite."""
    parsed_id = _parse_user_id(user_id)
    if parsed_id is None:
        return None

    try:
        with closing(sqlite3.connect(DATABASE_PATH)) as connection:
            connection.row_factory = sqlite3.Row
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(users)").fetchall()
            }
            active_expr = "is_active" if "is_active" in columns else "1 AS is_active"
            version_expr = (
                "session_version"
                if "session_version" in columns
                else "1 AS session_version"
            )
            user = connection.execute(
                f"""
                SELECT id, full_name, email, role, email_verified,
                       {active_expr}, {version_expr}
                FROM users
                WHERE id = ?
                """,
                (parsed_id,),
            ).fetchone()
    except sqlite3.Error:
        return None

    if user is None or not user["email_verified"] or not user["is_active"]:
        return None

    role = _normalize_role(user["role"])
    if role is None:
        _log_event(
            "INVALID_ROLE_DETECTED",
            "DENIED",
            target_user_id=parsed_id,
            metadata={"source": "database"},
        )
        return None

    return {
        "id": user["id"],
        "full_name": user["full_name"],
        "email": user["email"],
        "role": role,
        "is_active": bool(user["is_active"]),
        "session_version": int(user["session_version"]),
    }


def require_authenticated_user(user_id):
    """Enforce that user_id resolves to a verified, active database user."""
    user = get_authenticated_user(user_id)
    if user is None:
        _log_event(
            "UNAUTHORIZED_ACCESS",
            "DENIED",
            actor_user_id=user_id,
            metadata={"reason": "authentication_required"},
        )
        raise PermissionError("Authentication required.")
    return user


def has_permission(user_id, permission):
    """Check whether the DB-verified user holds the requested permission."""
    if not isinstance(permission, str):
        return False
    allowed_roles = PERMISSION_MATRIX.get(permission)
    if not allowed_roles:
        return False
    user = get_authenticated_user(user_id)
    if user is None:
        return False
    return user["role"] in allowed_roles


def require_permission(user_id, permission):
    """Enforce a permission from PERMISSION_MATRIX strictly against DB identity."""
    user = require_authenticated_user(user_id)
    allowed_roles = PERMISSION_MATRIX.get(permission)
    if not allowed_roles or user["role"] not in allowed_roles:
        _log_event(
            "PERMISSION_DENIED",
            "DENIED",
            actor_user_id=user["id"],
            metadata={
                "permission": str(permission),
                "role": user["role"],
            },
        )
        raise PermissionError(f"Permission denied: {permission}")
    return user


def require_admin(user_id):
    """Enforce administrator privileges using trusted database identity."""
    user = require_authenticated_user(user_id)
    if user["role"] != ROLE_ADMIN:
        _log_event(
            "PERMISSION_DENIED",
            "DENIED",
            actor_user_id=user["id"],
            metadata={
                "permission": "admin_access",
                "role": user["role"],
            },
        )
        raise PermissionError("Administrator privileges required.")
    return user


def require_resource_ownership(
    actor_user_id,
    owner_user_id,
    *,
    allow_admin=False,
    resource="resource",
):
    """Enforce server-side resource ownership (with optional explicit admin bypass)."""
    actor = require_authenticated_user(actor_user_id)
    owner_id = _parse_user_id(owner_user_id)
    if owner_id is None:
        _log_event(
            "PERMISSION_DENIED",
            "DENIED",
            actor_user_id=actor["id"],
            metadata={"resource": resource, "reason": "invalid_owner"},
        )
        raise PermissionError("Invalid resource owner.")

    if actor["id"] == owner_id:
        return actor

    if allow_admin and actor["role"] == ROLE_ADMIN:
        return actor

    _log_event(
        "PERMISSION_DENIED",
        "DENIED",
        actor_user_id=actor["id"],
        target_user_id=owner_id,
        metadata={"resource": resource, "reason": "ownership_mismatch"},
    )
    raise PermissionError(f"Unauthorized access to {resource}.")


def get_allowed_navigation_pages(user_id):
    """Return navigation pages authorized for the DB-verified user."""
    user = get_authenticated_user(user_id)
    if user is None:
        return []

    ordered_pages = [
        "Dashboard",
        "Upload & Compare",
        "Tender Analysis",
        "Supplier Impact",
        "AI Intelligence Dashboard",
        "AI Intelligence Reports",
        "Smart Action Planner",
        "My Action Planner",
        "User Management",
        "Security Audit Dashboard",
        "About Project",
    ]
    return [
        page_name
        for page_name in ordered_pages
        if user["role"] in PERMISSION_MATRIX.get(PAGE_PERMISSIONS.get(page_name, ""), frozenset())
    ]


def is_page_allowed(user_id, page_name):
    """Return True if the DB-verified user may access page_name (deny by default)."""
    if not isinstance(page_name, str):
        return False
    permission = PAGE_PERMISSIONS.get(page_name)
    if not permission:
        return False
    return has_permission(user_id, permission)


def require_page_access(user_id, page_name):
    """Enforce page-level authorization against the database (deny by default)."""
    permission = PAGE_PERMISSIONS.get(page_name) if isinstance(page_name, str) else None
    if not permission:
        user = require_authenticated_user(user_id)
        _log_event(
            "PERMISSION_DENIED",
            "DENIED",
            actor_user_id=user["id"],
            metadata={"permission": "unknown_page", "page": str(page_name)[:80]},
        )
        raise PermissionError("Access denied: unknown page.")
    return require_permission(user_id, permission)


# ============================================================
# SERVER-SIDE SESSION MANAGEMENT & REVOCATION
# ============================================================

def create_user_session(user_id):
    """Create a revocable server-side session and return its opaque token."""
    user = require_authenticated_user(user_id)
    token = secrets.token_urlsafe(32)
    token_hash = _hash_session_token(token)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=SESSION_TIMEOUT_MINUTES)

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.execute(
            """
            INSERT INTO user_sessions (
                token_hash,
                user_id,
                role_snapshot,
                session_version,
                created_at,
                last_activity_at,
                expires_at,
                revoked_at,
                revoked_reason
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)
            """,
            (
                token_hash,
                user["id"],
                user["role"],
                user["session_version"],
                now.isoformat(),
                now.isoformat(),
                expires_at.isoformat(),
            ),
        )
        connection.commit()

    return token


def revoke_session(session_token, *, reason="LOGOUT", actor_user_id=None):
    """Revoke one server-side session token."""
    if not isinstance(session_token, str) or not session_token:
        return False

    token_hash = _hash_session_token(session_token)
    now_iso = datetime.now(timezone.utc).isoformat()

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT user_id, revoked_at
            FROM user_sessions
            WHERE token_hash = ?
            """,
            (token_hash,),
        ).fetchone()

        if row is None or row["revoked_at"] is not None:
            return False

        connection.execute(
            """
            UPDATE user_sessions
            SET revoked_at = ?, revoked_reason = ?
            WHERE token_hash = ? AND revoked_at IS NULL
            """,
            (now_iso, str(reason)[:64], token_hash),
        )
        connection.commit()

    _log_event(
        "SESSION_REVOKED",
        "INFO",
        actor_user_id=actor_user_id if actor_user_id is not None else row["user_id"],
        target_user_id=row["user_id"],
        metadata={"reason": str(reason)[:64]},
    )
    return True


def revoke_all_user_sessions(
    target_user_id,
    *,
    reason="ADMIN_REVOCATION",
    actor_user_id=None,
):
    """Increment session_version and revoke all active sessions for one user."""
    parsed_target = _parse_user_id(target_user_id)
    if parsed_target is None:
        return 0

    now_iso = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            UPDATE users
            SET session_version = COALESCE(session_version, 1) + 1
            WHERE id = ?
            """,
            (parsed_target,),
        )
        cursor = connection.execute(
            """
            UPDATE user_sessions
            SET revoked_at = ?, revoked_reason = ?
            WHERE user_id = ? AND revoked_at IS NULL
            """,
            (now_iso, str(reason)[:64], parsed_target),
        )
        revoked_count = cursor.rowcount
        connection.commit()

    _log_event(
        "SESSION_REVOKED",
        "SUCCESS",
        actor_user_id=actor_user_id,
        target_user_id=parsed_target,
        metadata={"reason": str(reason)[:64], "revoked_count": revoked_count},
    )
    return revoked_count


def validate_user_session(session_token, *, expected_user_id=None):
    """Validate a server-side session token and refresh live DB identity/role."""
    if not isinstance(session_token, str) or not session_token:
        return None

    token_hash = _hash_session_token(session_token)
    now = datetime.now(timezone.utc)

    try:
        with closing(sqlite3.connect(DATABASE_PATH)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """
                SELECT user_id, role_snapshot, session_version,
                       last_activity_at, expires_at, revoked_at
                FROM user_sessions
                WHERE token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
    except sqlite3.Error:
        return None

    if row is None or row["revoked_at"] is not None:
        return None

    try:
        last_activity = datetime.fromisoformat(row["last_activity_at"])
        expires_at = datetime.fromisoformat(row["expires_at"])
    except (ValueError, TypeError):
        revoke_session(session_token, reason="INVALID_TIMESTAMP")
        return None

    if last_activity.tzinfo is None or expires_at.tzinfo is None:
        revoke_session(session_token, reason="INVALID_TIMESTAMP")
        return None

    inactive_seconds = (now - last_activity).total_seconds()
    if inactive_seconds < 0:
        revoke_session(session_token, reason="INVALID_TIMESTAMP")
        return None

    if inactive_seconds >= SESSION_TIMEOUT_MINUTES * 60 or expires_at <= now:
        revoke_session(session_token, reason="SESSION_EXPIRED")
        _log_event(
            "SESSION_EXPIRED",
            "INFO",
            actor_user_id=row["user_id"],
            target_user_id=row["user_id"],
        )
        return None

    if expected_user_id is not None:
        parsed_expected = _parse_user_id(expected_user_id)
        if parsed_expected is None or parsed_expected != row["user_id"]:
            revoke_session(session_token, reason="ACCOUNT_MISMATCH")
            return None

    user = get_authenticated_user(row["user_id"])
    if user is None:
        revoke_session(session_token, reason="ACCOUNT_INVALID")
        return None

    if user["session_version"] != int(row["session_version"]):
        revoke_session(session_token, reason="VERSION_REVOKED")
        return None

    new_expires = now + timedelta(minutes=SESSION_TIMEOUT_MINUTES)
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.execute(
            """
            UPDATE user_sessions
            SET last_activity_at = ?,
                expires_at = ?,
                role_snapshot = ?
            WHERE token_hash = ? AND revoked_at IS NULL
            """,
            (now.isoformat(), new_expires.isoformat(), user["role"], token_hash),
        )
        connection.commit()

    return user


# ============================================================
# ADMINISTRATOR USER MANAGEMENT & AUDIT ACCESS
# ============================================================

def _count_active_verified_admins(connection):
    return connection.execute(
        """
        SELECT COUNT(*)
        FROM users
        WHERE role = 'admin'
          AND email_verified = 1
          AND is_active = 1
        """
    ).fetchone()[0]


def list_users_for_admin(actor_user_id):
    """Return sanitized user accounts (no hashes or tokens) for admins only."""
    actor = require_permission(actor_user_id, "user_management")

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT u.id, u.full_name, u.email, u.role,
                   u.email_verified, u.is_active, u.created_at,
                   u.session_version,
                   (
                       SELECT COUNT(*)
                       FROM user_sessions s
                       WHERE s.user_id = u.id
                         AND s.revoked_at IS NULL
                   ) AS active_sessions
            FROM users u
            ORDER BY u.id ASC
            """
        ).fetchall()

    _log_event(
        "ADMIN_LIST_USERS",
        "SUCCESS",
        actor_user_id=actor["id"],
        metadata={"user_count": len(rows)},
    )

    return [
        {
            "id": row["id"],
            "full_name": row["full_name"],
            "email": row["email"],
            "role": row["role"],
            "email_verified": bool(row["email_verified"]),
            "is_active": bool(row["is_active"]),
            "created_at": row["created_at"],
            "active_sessions": int(row["active_sessions"]),
        }
        for row in rows
    ]


def set_user_role(actor_user_id, target_user_id, new_role):
    """Change a user's role safely with self-lockout and last-admin protection."""
    actor = require_permission(actor_user_id, "role_management")
    parsed_target = _parse_user_id(target_user_id)
    normalized_role = _normalize_role(new_role)

    if parsed_target is None:
        raise ValueError("Invalid target user ID.")

    if normalized_role is None:
        raise ValueError("Invalid role.")

    if actor["id"] == parsed_target and normalized_role != ROLE_ADMIN:
        _log_event(
            "ROLE_CHANGE_BLOCKED",
            "DENIED",
            actor_user_id=actor["id"],
            target_user_id=parsed_target,
            metadata={"reason": "self_demotion_blocked"},
        )
        raise ValueError("Administrators cannot remove their own admin role.")

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN IMMEDIATE")

        target = connection.execute(
            """
            SELECT id, role, email_verified, is_active
            FROM users
            WHERE id = ?
            """,
            (parsed_target,),
        ).fetchone()

        if target is None:
            raise ValueError("Target user not found.")

        old_role = _normalize_role(target["role"]) or "invalid"

        if (
            old_role == ROLE_ADMIN
            and normalized_role != ROLE_ADMIN
            and target["email_verified"]
            and target["is_active"]
            and _count_active_verified_admins(connection) <= 1
        ):
            _log_event(
                "ROLE_CHANGE_BLOCKED",
                "DENIED",
                actor_user_id=actor["id"],
                target_user_id=parsed_target,
                metadata={"reason": "last_admin_protected"},
            )
            raise ValueError("Cannot demote the last active administrator.")

        connection.execute(
            """
            UPDATE users
            SET role = ?,
                session_version = COALESCE(session_version, 1) + 1
            WHERE id = ?
            """,
            (normalized_role, parsed_target),
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        connection.execute(
            """
            UPDATE user_sessions
            SET revoked_at = ?, revoked_reason = 'ROLE_CHANGED'
            WHERE user_id = ? AND revoked_at IS NULL
            """,
            (now_iso, parsed_target),
        )
        connection.commit()

    _log_event(
        "ROLE_CHANGED",
        "SUCCESS",
        actor_user_id=actor["id"],
        target_user_id=parsed_target,
        metadata={"old_role": old_role, "new_role": normalized_role},
    )

    return {
        "id": parsed_target,
        "old_role": old_role,
        "new_role": normalized_role,
    }


def set_user_active_status(actor_user_id, target_user_id, is_active):
    """Activate or deactivate an account with self-lockout and last-admin protection."""
    actor = require_permission(actor_user_id, "user_management")
    parsed_target = _parse_user_id(target_user_id)
    if parsed_target is None:
        raise ValueError("Invalid target user ID.")

    new_active = bool(is_active)

    if actor["id"] == parsed_target and not new_active:
        _log_event(
            "ACCOUNT_STATUS_BLOCKED",
            "DENIED",
            actor_user_id=actor["id"],
            target_user_id=parsed_target,
            metadata={"reason": "self_deactivation_blocked"},
        )
        raise ValueError("Administrators cannot deactivate their own account.")

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN IMMEDIATE")

        target = connection.execute(
            """
            SELECT id, role, email_verified, is_active
            FROM users
            WHERE id = ?
            """,
            (parsed_target,),
        ).fetchone()

        if target is None:
            raise ValueError("Target user not found.")

        if (
            not new_active
            and target["role"] == ROLE_ADMIN
            and target["email_verified"]
            and target["is_active"]
            and _count_active_verified_admins(connection) <= 1
        ):
            _log_event(
                "ACCOUNT_STATUS_BLOCKED",
                "DENIED",
                actor_user_id=actor["id"],
                target_user_id=parsed_target,
                metadata={"reason": "last_admin_protected"},
            )
            raise ValueError("Cannot deactivate the last active administrator.")

        if new_active:
            connection.execute(
                "UPDATE users SET is_active = 1 WHERE id = ?",
                (parsed_target,),
            )
        else:
            connection.execute(
                """
                UPDATE users
                SET is_active = 0,
                    session_version = COALESCE(session_version, 1) + 1
                WHERE id = ?
                """,
                (parsed_target,),
            )
            now_iso = datetime.now(timezone.utc).isoformat()
            connection.execute(
                """
                UPDATE user_sessions
                SET revoked_at = ?, revoked_reason = 'ACCOUNT_DEACTIVATED'
                WHERE user_id = ? AND revoked_at IS NULL
                """,
                (now_iso, parsed_target),
            )
        connection.commit()

    _log_event(
        "ACCOUNT_ACTIVATED" if new_active else "ACCOUNT_DEACTIVATED",
        "SUCCESS",
        actor_user_id=actor["id"],
        target_user_id=parsed_target,
        metadata={"is_active": new_active},
    )
    return {"id": parsed_target, "is_active": new_active}


def admin_revoke_user_sessions(actor_user_id, target_user_id):
    """Revoke all active sessions for a target user (admin-only)."""
    actor = require_permission(actor_user_id, "user_management")
    parsed_target = _parse_user_id(target_user_id)
    if parsed_target is None:
        raise ValueError("Invalid target user ID.")
    return revoke_all_user_sessions(
        parsed_target,
        reason="ADMIN_REVOCATION",
        actor_user_id=actor["id"],
    )


def get_security_audit_logs(
    actor_user_id,
    *,
    limit=200,
    event_type=None,
    action_result=None,
):
    """Read security audit events (strictly restricted to administrators)."""
    require_permission(actor_user_id, "security_audit")
    return security_audit.fetch_audit_events(
        DATABASE_PATH,
        limit=limit,
        event_type=event_type,
        action_result=action_result,
    )


def check_security_audit_integrity(actor_user_id):
    """Verify hash-chain integrity of audit logs (strictly admin-only)."""
    require_permission(actor_user_id, "security_audit")
    return security_audit.verify_audit_log_integrity(DATABASE_PATH)

# ============================================================
# RESEND EMAIL VERIFICATION
# ============================================================



def resend_verification_email(email):

    email = email.strip().lower()

    if not email:
        return False, "Enter your email address."

    generic_message = (
        "If your account needs verification, "
        "a new link will be sent."
    )

    now = datetime.now(timezone.utc)

    try:
        with sqlite3.connect(DATABASE_PATH) as connection:

            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")

            connection.execute("""
                CREATE TABLE IF NOT EXISTS verification_resend_requests (
                    email TEXT PRIMARY KEY,
                    last_requested_at TEXT NOT NULL
                )
            """)

            previous = connection.execute("""
                SELECT last_requested_at
                FROM verification_resend_requests
                WHERE email = ?
            """, (email,)).fetchone()

            if previous:
                previous_time = datetime.fromisoformat(
                    previous["last_requested_at"]
                )

                if now - previous_time < timedelta(minutes=2):
                    return True, generic_message

            connection.execute("""
                INSERT INTO verification_resend_requests (
                    email, last_requested_at
                )
                VALUES (?, ?)
                ON CONFLICT(email)
                DO UPDATE SET
                    last_requested_at = excluded.last_requested_at
            """, (email, now.isoformat()))

            user = connection.execute("""
                SELECT id, full_name, email, email_verified
                FROM users
                WHERE email = ?
            """, (email,)).fetchone()

            if user is None or user["email_verified"]:
                return True, generic_message

            token, token_hash, expires_at = (
                create_verification_token()
            )

            connection.execute("""
                UPDATE users
                SET verification_token_hash = ?,
                    verification_expires_at = ?
                WHERE id = ?
                  AND email_verified = 0
            """, (
                token_hash,
                expires_at,
                user["id"]
            ))

            connection.commit()

        success, message = send_verification_email(
            user["email"],
            user["full_name"],
            token
        )

        if not success:
            with sqlite3.connect(DATABASE_PATH) as connection:
                connection.execute("""
                    UPDATE users
                    SET verification_token_hash = NULL,
                        verification_expires_at = NULL
                    WHERE id = ?
                      AND verification_token_hash = ?
                """, (user["id"], token_hash))

            return False, message

        return True, "A new verification link has been sent."

    except (ValueError, TypeError, sqlite3.Error):
        return False, "Unable to process the verification request."



# ============================================================
# SESSION INACTIVITY SECURITY
# ============================================================

def check_session_timeout():

    if not st.session_state.get("authenticated", False):
        return

    now = datetime.now(timezone.utc)
    current_user = st.session_state.get("current_user")
    last_activity = st.session_state.get("last_activity")
    session_token = st.session_state.get("session_token")
    session_user_id = st.session_state.get("session_user_id")

    def invalidate_session(expired=False, reason="INVALID"):
        if session_token:
            revoke_session(
                session_token,
                reason=reason,
                actor_user_id=session_user_id,
            )
        for key in SENSITIVE_SESSION_KEYS:
            st.session_state.pop(key, None)
        if expired:
            st.session_state["session_expired"] = True

    if not isinstance(current_user, dict):
        invalidate_session(reason="INVALID_SESSION_USER")
        return

    if not isinstance(last_activity, datetime) or last_activity.tzinfo is None:
        invalidate_session(reason="INVALID_TIMESTAMP")
        return

    inactive_duration = (now - last_activity).total_seconds()
    if inactive_duration < 0:
        invalidate_session(reason="INVALID_TIMESTAMP")
        return

    if inactive_duration >= SESSION_TIMEOUT_MINUTES * 60:
        invalidate_session(expired=True, reason="SESSION_EXPIRED")
        return

    expected_id = session_user_id if session_user_id is not None else current_user.get("id")
    if _parse_user_id(current_user.get("id")) != _parse_user_id(expected_id):
        invalidate_session(reason="ACCOUNT_MISMATCH")
        return

    if session_token:
        verified_user = validate_user_session(
            session_token,
            expected_user_id=expected_id,
        )
    else:
        invalidate_session(reason="MISSING_SESSION_TOKEN")
        return

    if verified_user is None:
        invalidate_session(reason="SESSION_INVALID")
        return

    st.session_state["current_user"] = verified_user
    st.session_state["session_user_id"] = verified_user["id"]
    st.session_state["last_activity"] = now


# ============================================================
# LOGOUT
# ============================================================


def logout_user():

    session_token = st.session_state.get("session_token")
    current_user = st.session_state.get("current_user")
    actor_id = current_user.get("id") if isinstance(current_user, dict) else None

    if session_token:
        revoke_session(session_token, reason="LOGOUT", actor_user_id=actor_id)

    _log_event(
        "LOGOUT",
        "SUCCESS",
        actor_user_id=actor_id,
        target_user_id=actor_id,
    )

    st.session_state.clear()

    st.rerun()



# ============================================================
# LOGIN AND REGISTRATION INTERFACE
# ============================================================



def render_auth_page():

    # ============================================================
    # INITIALIZATION
    # ============================================================

    init_auth_database()

    # ============================================================
    # EMAIL VERIFICATION
    # ============================================================

    verification_token = st.query_params.get("verify")

    if verification_token:

        success, message = verify_email_token(
            verification_token
        )

        st.query_params.clear()

        if success:
            st.success(message)
        else:
            st.error(message)

    # ============================================================
    # PASSWORD RESET
    # ============================================================

    reset_token = st.query_params.get("reset")

    if reset_token:

        st.markdown("## Reset Your Password")

        with st.form("password_reset_form"):

            new_password = st.text_input(
                "New Password",
                type="password"
            )

            confirm_password = st.text_input(
                "Confirm New Password",
                type="password"
            )

            submitted = st.form_submit_button(
                "Reset Password",
                width="stretch"
            )

        if submitted:

            if new_password != confirm_password:

                st.error("Passwords do not match.")

            else:

                success, message = reset_user_password(
                    reset_token,
                    new_password
                )

                if success:

                    st.session_state["password_reset_notice"] = message
                    st.query_params.clear()
                    st.rerun()

                else:
                    st.error(message)

        return False

    # ============================================================
    # SESSION MANAGEMENT
    # ============================================================

    reset_notice = st.session_state.pop(
        "password_reset_notice",
        None
    )

    if reset_notice:
        st.success(reset_notice)

    if st.session_state.get("authenticated", False):
        check_session_timeout()

    if st.session_state.get("authenticated", False):
        return True

    if st.session_state.pop("session_expired", False):

        st.warning(
            "Your session expired after 30 minutes of inactivity. "
            "Please log in again."
        )

    # ============================================================
    # PREMIUM ASHMORA + TENDER AI DESIGN
    # ============================================================

    st.html("""
    <style>

    .stApp {
        background:
            radial-gradient(
                ellipse at 10% 15%,
                rgba(0, 174, 220, 0.10),
                transparent 40%
            ),
            radial-gradient(
                ellipse at 90% 85%,
                rgba(34, 91, 160, 0.12),
                transparent 40%
            ),
            #070D18;
        color: #EAF4FF;
    }

    .block-container,
    .stMainBlockContainer {
        width: 100% !important;
        max-width: 1680px !important;
        padding: 2.2rem 3.2rem 2.5rem !important;
        margin-left: auto !important;
        margin-right: auto !important;
    }

    header[data-testid="stHeader"] {
        background: transparent;
    }

    /* ASHMORA BRAND PANEL */

    .ashmora-hero {
        position: relative;
        min-height: 730px;
        height: 100%;
        overflow: hidden;
        padding: 42px;
        border-radius: 23px;
        border: 1px solid rgba(80,205,235,0.23);
        background:
            linear-gradient(
                145deg,
                #10243A,
                #081321 75%
            );
        box-shadow: 0 25px 80px rgba(0,0,0,0.30);
    }

    .ashmora-hero::before {
        content: "";
        position: absolute;
        inset: 0;
        pointer-events: none;
        background-image:
            linear-gradient(
                rgba(93,197,224,0.035) 1px,
                transparent 1px
            ),
            linear-gradient(
                90deg,
                rgba(93,197,224,0.035) 1px,
                transparent 1px
            );
        background-size: 36px 36px;
    }

    .ashmora-brand-row {
        position: relative;
        display: flex;
        align-items: center;
        gap: 17px;
    }

    .ashmora-symbol {
        position: relative;
        width: 65px;
        height: 65px;
        flex-shrink: 0;
        display: grid;
        place-items: center;
        filter: drop-shadow(0 0 12px rgba(66,214,245,0.30));
    }

    .symbol-frame {
        position: absolute;
        width: 48px;
        height: 48px;
        border: 2px solid #55D8F0;
        transform: rotate(45deg);
        border-radius: 9px;
        box-shadow: 0 0 15px rgba(85,216,240,0.2);
    }

    .symbol-inner {
        position: absolute;
        width: 29px;
        height: 29px;
        border: 1.5px solid #B4C8D7;
        transform: rotate(-20deg);
    }

    .symbol-core {
        width: 10px;
        height: 10px;
        border-radius: 50%;
        background: #55D8F0;
        box-shadow: 0 0 14px #55D8F0;
        z-index: 2;
    }

    .ashmora-wordmark {
        color: #F2F8FF;
        font-size: 35px;
        font-weight: 800;
        letter-spacing: 5px;
        line-height: 1.2;
    }

    .ashmora-category {
        margin-top: 6px;
        color: #73DDF2;
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 3px;
    }

    .ashmora-tagline {
        position: relative;
        margin-top: 24px;
        color: #B5C8D8;
        font-size: 17px;
        font-weight: 500;
        letter-spacing: 0.2px;
    }

    .ashmora-tagline strong {
        color: #65DDF5;
    }

    /* INTELLIGENCE VISUALIZATION */

    .intelligence-visual {
        position: relative;
        margin-top: 48px;
        padding: 23px;
        border: 1px solid rgba(91,202,231,0.20);
        border-radius: 17px;
        background: rgba(12,30,48,0.75);
    }

    .visual-heading {
        display: flex;
        justify-content: space-between;
        color: #A9C3D7;
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 2px;
    }

    .visual-status {
        color: #63E3C2;
    }

    .ai-network {
        position: relative;
        width: 100%;
        height: 170px;
        margin-top: 15px;
        overflow: hidden;
    }

    .network-line {
        position: absolute;
        height: 1px;
        background: linear-gradient(90deg, transparent, #55D8F0, transparent);
        transform-origin: left center;
        opacity: 0.7;
        animation: network-glow 3s ease-in-out infinite alternate;
    }

    .line-1 { top: 50%; left: 7%; width: 86%; }
    .line-2 { top: 22%; left: 25%; width: 55%; transform: rotate(25deg); }
    .line-3 { top: 78%; left: 25%; width: 55%; transform: rotate(-25deg); }
    .line-4 { top: 50%; left: 25%; width: 50%; transform: rotate(-28deg); }
    .line-5 { top: 50%; left: 25%; width: 50%; transform: rotate(28deg); }
    .line-6 { top: 50%; left: 50%; width: 30%; transform: rotate(90deg); }

    .network-node {
        position: absolute;
        width: 10px;
        height: 10px;
        border: 2px solid #55D8F0;
        border-radius: 50%;
        background: #102F48;
        box-shadow: 0 0 12px rgba(85,216,240,0.5);
        animation: node-pulse 2.5s ease-in-out infinite;
    }

    .node-1 { left: 7%; top: 47%; }
    .node-2 { left: 25%; top: 20%; }
    .node-3 { left: 25%; top: 75%; }
    .node-4 { right: 25%; top: 20%; }
    .node-5 { right: 25%; top: 75%; }
    .node-6 { right: 7%; top: 47%; }

    .network-center {
        position: absolute;
        left: 50%;
        top: 50%;
        transform: translate(-50%, -50%);
        width: 45px;
        height: 45px;
        display: grid;
        place-items: center;
        border: 2px solid #55D8F0;
        border-radius: 50%;
        background: #103B52;
        color: #75E7F8;
        font-size: 13px;
        font-weight: 800;
        box-shadow: 0 0 22px rgba(85,216,240,0.35);
    }

    @keyframes network-glow {
        from { opacity: 0.3; }
        to { opacity: 0.9; }
    }

    @keyframes node-pulse {
        0%, 100% {
            opacity: 0.65;
            box-shadow: 0 0 7px rgba(85,216,240,0.35);
        }
        50% {
            opacity: 1;
            box-shadow: 0 0 15px rgba(85,216,240,0.8);
        }
    }

    /* TENDER AI PRODUCT IDENTITY */

    .tender-product {
        position: relative;
        margin-top: 48px;
        padding-left: 17px;
        border-left: 2px solid #46CDEB;
    }

    .product-label {
        color: #75D9EF;
        font-size: 10px;
        letter-spacing: 3px;
        font-weight: 700;
    }

    .product-name {
        margin-top: 8px;
        color: #F3F8FF;
        font-size: 36px;
        font-weight: 800;
        letter-spacing: 2px;
    }

    .product-subtitle {
        color: #63D6F0;
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 3px;
    }

    .product-description {
        max-width: 410px;
        margin-top: 13px;
        color: #A9BCCE;
        font-size: 14px;
        line-height: 1.8;
    }

    .brand-relationship {
        position: relative;
        margin-top: 36px;
        padding-top: 20px;
        border-top: 1px solid rgba(130,174,199,0.17);
        color: #B9C9D8;
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 2px;
    }

    /* AUTHENTICATION CARD */

    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: rgba(13,26,43,0.88);
        border: 1px solid rgba(89,192,222,0.22);
        border-radius: 22px;
        padding: 24px;
        box-shadow: 0 24px 65px rgba(0,0,0,0.32);
    }

    .auth-eyebrow {
        color: #62D5EF;
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 3px;
    }

    .auth-heading {
        margin-top: 15px;
        color: #F2F7FC;
        font-size: 32px;
        font-weight: 750;
    }

    .auth-description {
        margin-top: 9px;
        margin-bottom: 25px;
        color: #A2B5C8;
        font-size: 13px;
        line-height: 1.7;
    }

    /* INPUTS */

    div[data-testid="stTextInput"] label {
        color: #C5D5E3 !important;
        font-size: 12px !important;
        font-weight: 600 !important;
    }

    div[data-testid="stTextInput"] input {
        background: #0B1726 !important;
        color: #F0F7FF !important;
        border: 1px solid #30475E !important;
        border-radius: 9px !important;
        min-height: 44px;
    }

    div[data-testid="stTextInput"] input:focus {
        border-color: #45CDEB !important;
        box-shadow:
            0 0 0 2px rgba(69,205,235,0.13) !important;
    }

    div[data-testid="stCheckbox"] label {
        color: #AFC2D4 !important;
        font-size: 12px !important;
    }

    /* BUTTONS */

    div[data-testid="stFormSubmitButton"] button,
    div[data-testid="stButton"] button {
        border-radius: 9px !important;
        min-height: 44px;
        font-weight: 700 !important;
        transition: all 0.2s ease !important;
    }

    div[data-testid="stFormSubmitButton"] button[kind="primary"],
    div[data-testid="stFormSubmitButton"] button[data-testid="stBaseButton-primary"],
    div[data-testid="stFormSubmitButton"] button[data-testid="stBaseButton-primaryFormSubmit"],
    div[data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"] {
        background: #087FAE !important;
        background-color: #087FAE !important;
        color: #FFFFFF !important;
        border: 1px solid #45CDEB !important;
        box-shadow: 0 0 18px rgba(69,205,235,0.14) !important;
    }

    div[data-testid="stFormSubmitButton"] button[kind="primary"]:hover,
    div[data-testid="stFormSubmitButton"] button[data-testid="stBaseButton-primary"]:hover,
    div[data-testid="stFormSubmitButton"] button[data-testid="stBaseButton-primaryFormSubmit"]:hover,
    div[data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"]:hover {
        background: #0A96C8 !important;
        background-color: #0A96C8 !important;
        border-color: #75E7F8 !important;
        color: #FFFFFF !important;
    }

    div[data-testid="stFormSubmitButton"] button:hover,
    div[data-testid="stButton"] button:hover {
        border-color: #57D7F1 !important;
        transform: translateY(-1px);
        box-shadow: 0 5px 18px rgba(42,190,222,0.15);
    }

    /* TABS */

    button[data-baseweb="tab"] {
        color: #AFC2D4 !important;
        font-size: 12px !important;
    }

    button[data-baseweb="tab"][aria-selected="true"] {
        color: #67D9F1 !important;
    }

    /* POWERED BY ASHMORA */

    .powered-brand {
        margin-top: 24px;
        padding-top: 17px;
        border-top: 1px solid rgba(115,167,194,0.17);
        text-align: center;
    }

    .powered-label {
        color: #8CA4B8;
        font-size: 9px;
        font-weight: 700;
        letter-spacing: 3px;
    }

    .powered-name {
        margin-top: 6px;
        color: #DDF7FF;
        font-size: 21px;
        font-weight: 800;
        letter-spacing: 4px;
    }

    .powered-caption {
        margin-top: 5px;
        color: #63CDE7;
        font-size: 10px;
    }

    /* RESPONSIVE */

    @media (max-width: 900px) {

        .block-container,
        .stMainBlockContainer {
            padding: 1.2rem 1.1rem !important;
        }

        .ashmora-hero {
            min-height: auto;
            padding: 27px;
        }

        .product-name {
            font-size: 29px;
        }

        .ashmora-wordmark {
            font-size: 28px;
        }
    }

    @media (max-width: 480px) {

        .ashmora-hero {
            padding: 19px;
        }

        .ashmora-symbol {
            width: 49px;
            height: 49px;
        }

        .ashmora-wordmark {
            font-size: 23px;
            letter-spacing: 3px;
        }

        .product-name {
            font-size: 26px;
        }

        .auth-heading {
            font-size: 25px;
        }
    }

    </style>
    """)

    # ============================================================
    # TWO-PANEL LAYOUT
    # ============================================================

    left_panel, right_panel = st.columns(
        [1.08, 0.92],
        gap="large",
        vertical_alignment="center"
    )

    # ============================================================
    # LEFT PANEL — ASHMORA BRAND
    # ============================================================

    with left_panel:

        st.html("""
        <section class="ashmora-hero">

            <div class="ashmora-brand-row">

                <div class="ashmora-symbol" aria-hidden="true">
                    <div class="symbol-frame"></div>
                    <div class="symbol-inner"></div>
                    <div class="symbol-core"></div>
                </div>

                <div>

                    <div class="ashmora-wordmark">
                        ASHMORA
                    </div>

                    <div class="ashmora-category">
                        AI & TECHNOLOGY INNOVATION
                    </div>

                </div>

            </div>

            <div class="ashmora-tagline">
                Beyond Innovation.
                <strong>Into Intelligence.</strong>
            </div>

            <div class="intelligence-visual">

                <div class="visual-heading">
                    <span>INTELLIGENCE ENGINE</span>
                    <span class="visual-status">
                        ● SYSTEM ACTIVE
                    </span>
                </div>

                <div class="ai-network" aria-hidden="true">
                    <div class="network-line line-1"></div>
                    <div class="network-line line-2"></div>
                    <div class="network-line line-3"></div>
                    <div class="network-line line-4"></div>
                    <div class="network-line line-5"></div>
                    <div class="network-line line-6"></div>

                    <div class="network-node node-1"></div>
                    <div class="network-node node-2"></div>
                    <div class="network-node node-3"></div>
                    <div class="network-node node-4"></div>
                    <div class="network-node node-5"></div>
                    <div class="network-node node-6"></div>

                    <div class="network-center">AI</div>
                </div>

                <div class="visual-heading">
                    <span>DOCUMENT ANALYSIS</span>
                    <span>DATA INTELLIGENCE</span>
                </div>

            </div>

            <div class="tender-product">

                <div class="product-label">
                    INTELLIGENCE PRODUCT / 01
                </div>

                <div class="product-name">
                    TENDER AI
                </div>

                <div class="product-subtitle">
                    INTELLIGENCE PLATFORM
                </div>

                <div class="product-description">
                    Transforming Tender Data into Strategic
                    Intelligence. Discover document changes,
                    understand supplier impact and make
                    informed decisions.
                </div>

            </div>

            <div class="brand-relationship">
                TENDER AI — A PRODUCT BY ASHMORA
            </div>

        </section>
        """)

    # ============================================================
    # RIGHT PANEL — LOGIN AND REGISTRATION
    # ============================================================

    with right_panel:

        with st.container(border=True):

            st.html("""
            <div class="auth-eyebrow">
                SECURE INTELLIGENCE ACCESS
            </div>

            <div class="auth-heading">
                Welcome Back
            </div>

            <div class="auth-description">
                Sign in to access your TENDER AI intelligence workspace.
            </div>
            """)

            login_tab, register_tab = st.tabs([
                "SIGN IN",
                "CREATE ACCOUNT"
            ])

            # ====================================================
            # LOGIN
            # ====================================================

            with login_tab:

                show_password = st.checkbox(
                    "Show password",
                    key="login_show_password"
                )

                with st.form("login_form"):

                    email = st.text_input(
                        "Email Address",
                        key="login_email",
                        placeholder="Enter your registered email"
                    )

                    password = st.text_input(
                        "Password",
                        type="default" if show_password else "password",
                        key="login_password",
                        placeholder="Enter your password"
                    )

                    submitted = st.form_submit_button(
                        "Sign In  →",
                        width="stretch",
                        type="primary"
                    )

                if submitted:

                    if not email.strip() or not password:

                        st.error(
                            "Enter your email and password."
                        )

                    else:

                        user = authenticate_user(
                            email,
                            password
                        )

                        if user:
                            session_token = create_user_session(user["id"])

                            st.session_state.clear()

                            st.session_state["authenticated"] = True

                            st.session_state["current_user"] = user

                            st.session_state["session_user_id"] = user["id"]

                            st.session_state["session_token"] = session_token

                            st.session_state["last_activity"] = (
                                datetime.now(timezone.utc)
                            )

                            st.success("Login successful.")

                            st.rerun()

                        else:

                            if is_login_locked(
                                email.strip().lower()
                            ):

                                st.error(
                                    "Too many failed login attempts. "
                                    "Please try again after 15 minutes."
                                )

                            else:

                                st.error(
                                    "Invalid email or password."
                                )

                # FORGOT PASSWORD

                with st.expander("Forgot your password?"):

                    reset_email = st.text_input(
                        "Registered email address",
                        key="password_reset_email"
                    )

                    if st.button(
                        "Send Password Reset Link",
                        width="stretch",
                        key="send_password_reset"
                    ):

                        success, message = request_password_reset(
                            reset_email
                        )

                        if success:
                            st.success(message)
                        else:
                            st.error(message)

                # RESEND VERIFICATION

                with st.expander(
                    "Didn't receive verification email?"
                ):

                    resend_email = st.text_input(
                        "Registered email address",
                        key="resend_verification_email"
                    )

                    if st.button(
                        "Resend Verification Email",
                        width="stretch",
                        key="resend_verification"
                    ):

                        success, message = resend_verification_email(
                            resend_email
                        )

                        if success:
                            st.success(message)
                        else:
                            st.error(message)

            # ====================================================
            # REGISTRATION
            # ====================================================

            with register_tab:

                st.markdown(
                    "Create your secure TENDER AI account."
                )

                with st.form("registration_form"):

                    full_name = st.text_input(
                        "Full Name"
                    )

                    email = st.text_input(
                        "Email Address",
                        key="register_email"
                    )

                    password = st.text_input(
                        "Create Password",
                        type="password",
                        key="register_password"
                    )

                    confirm_password = st.text_input(
                        "Confirm Password",
                        type="password"
                    )

                    st.caption(
                        "Password must contain at least 10 characters."
                    )

                    submitted = st.form_submit_button(
                        "Create Account  →",
                        width="stretch",
                        type="primary"
                    )

                if submitted:

                    if password != confirm_password:

                        st.error("Passwords do not match.")

                    else:

                        success, message = register_user(
                            full_name,
                            email,
                            password
                        )

                        if success:

                            st.success(message)

                            st.info(
                                "You cannot log in until your "
                                "email is verified."
                            )

                        else:

                            st.error(message)

            # ====================================================
            # POWERED BY ASHMORA
            # ====================================================

            st.html("""
            <div class="powered-brand">

                <div class="powered-label">
                    POWERED BY
                </div>

                <div class="powered-name">
                    ASHMORA
                </div>

                <div class="powered-caption">
                    Beyond Innovation. Into Intelligence.
                </div>

            </div>
            """)

    return False


