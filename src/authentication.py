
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

import streamlit as st


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

AUTH_DIR = BASE_DIR / "data" / "authentication"
DATABASE_PATH = AUTH_DIR / "users.db"

PBKDF2_ITERATIONS = 600_000
ADMIN_EMAIL = "dharsansaravanan2008@gmail.com"


# ============================================================
# DATABASE INITIALIZATION
# ============================================================



def init_auth_database():

    AUTH_DIR.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DATABASE_PATH) as connection:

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
            "role": "TEXT NOT NULL DEFAULT 'user'"
        }

        for column, definition in new_columns.items():

            if column not in existing_columns:
                connection.execute(
                    f"ALTER TABLE users ADD COLUMN {column} {definition}"
                )

        # Assign administrator privileges only to the configured account.
        connection.execute("""
            UPDATE users
            SET role = CASE
                WHEN LOWER(TRIM(email)) = ? THEN 'admin'
                ELSE 'user'
            END
        """, (ADMIN_EMAIL.lower(),))

        connection.commit()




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

    with sqlite3.connect(DATABASE_PATH) as connection:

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

    with sqlite3.connect(DATABASE_PATH) as connection:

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

    with sqlite3.connect(DATABASE_PATH) as connection:

        connection.execute("""
            DELETE FROM login_attempts
            WHERE email = ?
        """, (email,))

        connection.commit()


# ============================================================
# USER LOGIN
# ============================================================


def authenticate_user(email, password):

    email = email.strip().lower()

    if is_login_locked(email):
        return None

    with sqlite3.connect(DATABASE_PATH) as connection:

        connection.row_factory = sqlite3.Row

        user = connection.execute("""
            SELECT *
            FROM users
            WHERE email = ?
        """, (email,)).fetchone()

    if user is None:
        record_failed_login(email)
        return None

    if not verify_password(
        password,
        user["password_hash"],
        user["password_salt"]
    ):
        record_failed_login(email)
        return None

    if not user["email_verified"]:
        return None

    reset_login_attempts(email)

    return {
        "id": user["id"],
        "full_name": user["full_name"],
        "email": user["email"],
        "role": user["role"]
    }

def get_authenticated_user(user_id):

    if user_id is None:
        return None

    with sqlite3.connect(DATABASE_PATH) as connection:

        connection.row_factory = sqlite3.Row

        user = connection.execute("""
            SELECT id, full_name, email, role, email_verified
            FROM users
            WHERE id = ?
        """, (user_id,)).fetchone()

    if user is None or not user["email_verified"]:
        return None

    email = user["email"].strip().lower()

    role = (
        "admin"
        if email == ADMIN_EMAIL.lower()
        else "user"
    )

    return {
        "id": user["id"],
        "full_name": user["full_name"],
        "email": user["email"],
        "role": role
    }

def require_admin(user_id):
    """Enforce administrator permissions using database identity."""

    if user_id is None:
        raise PermissionError("Authentication required.")

    user = get_authenticated_user(user_id)

    if user is None:
        raise PermissionError("User account not found.")

    if (
        user.get("role") != "admin"
        or user.get("email", "").strip().lower() != ADMIN_EMAIL.lower()
    ):
        raise PermissionError(
            "Administrator privileges required."
        )

    with sqlite3.connect(DATABASE_PATH) as connection:

        database_role = connection.execute("""
            SELECT role
            FROM users
            WHERE id = ?
              AND email_verified = 1
        """, (user_id,)).fetchone()

    if database_role is None or database_role[0] != "admin":
        raise PermissionError(
            "Administrator privileges required."
        )

    return user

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

    def invalidate_session(expired=False):

        for key in (
            "authenticated",
            "current_user",
            "last_activity"
        ):
            st.session_state.pop(key, None)

        if expired:
            st.session_state["session_expired"] = True

    if not isinstance(current_user, dict):
        invalidate_session()
        return

    if not isinstance(last_activity, datetime):
        invalidate_session()
        return

    if last_activity.tzinfo is None:
        invalidate_session()
        return

    inactive_duration = (
        now - last_activity
    ).total_seconds()

    if inactive_duration < 0:
        invalidate_session()
        return

    if inactive_duration >= SESSION_TIMEOUT_MINUTES * 60:
        invalidate_session(expired=True)
        return

    verified_user = get_authenticated_user(
        current_user.get("id")
    )

    if verified_user is None:
        invalidate_session()
        return

    st.session_state["current_user"] = verified_user
    st.session_state["last_activity"] = now


# ============================================================
# LOGOUT
# ============================================================


def logout_user():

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
                            st.session_state.clear()

                            st.session_state["authenticated"] = True

                            st.session_state["current_user"] = user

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


