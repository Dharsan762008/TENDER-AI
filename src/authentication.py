
from pathlib import Path
import sqlite3
import hashlib
import os
import hmac
import secrets
import re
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

                # Login rate-limiting records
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
            "email_verified":
                "INTEGER NOT NULL DEFAULT 0",
            "verification_token_hash":
                "TEXT",
            "verification_expires_at":
                "TEXT",
            "password_reset_token_hash":
                "TEXT",
            "password_reset_expires_at":
                "TEXT",
        }

        for column, definition in new_columns.items():

            if column not in existing_columns:

                connection.execute(
                    f"ALTER TABLE users ADD COLUMN {column} {definition}"
                )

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

    # Check account lockout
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

    # Reset failed attempts after successful login
    reset_login_attempts(email)

    return {
        "id": user["id"],
        "full_name": user["full_name"],
        "email": user["email"]
    }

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

    last_activity = st.session_state.get("last_activity")

    if last_activity:

        inactive_duration = (
            now - last_activity
        ).total_seconds()

        if inactive_duration >= SESSION_TIMEOUT_MINUTES * 60:

            for key in (
                "authenticated",
                "current_user",
                "last_activity"
            ):
                st.session_state.pop(key, None)

            st.session_state["session_expired"] = True
            return

    st.session_state["last_activity"] = now


# ============================================================
# LOGOUT
# ============================================================


def logout_user():

    for key in (
        "authenticated",
        "current_user",
        "last_activity"
    ):
        st.session_state.pop(key, None)

    st.rerun()



# ============================================================
# LOGIN AND REGISTRATION INTERFACE
# ============================================================


def render_auth_page():

    # Initialize database before processing tokens
    init_auth_database()

    # Process email verification link
    verification_token = st.query_params.get("verify")

    if verification_token:

        success, message = verify_email_token(verification_token)

        st.query_params.clear()

        if success:
            st.success(message)
        else:
            st.error(message)

    # Process password reset link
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

    # Display password reset success after rerun
    reset_notice = st.session_state.pop(
        "password_reset_notice",
        None
    )

    if reset_notice:
        st.success(reset_notice)

    # Check authenticated session independently
    if st.session_state.get("authenticated", False):
        check_session_timeout()

    if st.session_state.get("authenticated", False):
        return True

    if st.session_state.pop("session_expired", False):
        st.warning(
            "Your session expired after 30 minutes of inactivity. "
            "Please log in again."
        )

    st.markdown("""
        <style>

        .auth-container {
            max-width: 520px;
            margin: 55px auto 20px auto;
            padding: 25px;
            border-radius: 18px;
            background: rgba(25, 35, 65, 0.45);
            border: 1px solid rgba(120, 140, 200, 0.25);
        }

        .auth-title {
            text-align: center;
            font-size: 36px;
            font-weight: 800;
            letter-spacing: 2px;
            color: #75A9FF;
        }

        .auth-subtitle {
            text-align: center;
            font-size: 14px;
            color: #AAB8D0;
            margin-bottom: 25px;
        }

        </style>

        <div class="auth-container">
            <div class="auth-title">TENDER AI</div>
            <div class="auth-subtitle">
                Intelligent Tender Change & Bid Impact Platform
            </div>
        </div>
    """, unsafe_allow_html=True)

    login_tab, register_tab = st.tabs([
        "Login",
        "Create Account"
    ])

    with login_tab:

        st.subheader("Welcome Back")

        with st.form("login_form"):

            email = st.text_input(
                "Email Address",
                key="login_email"
            )

            password = st.text_input(
                "Password",
                type="password",
                key="login_password"
            )

            submitted = st.form_submit_button(
                "Login",
                width="stretch"
            )

        if submitted:

            if not email.strip() or not password:
                st.error("Enter your email and password.")

            else:

                user = authenticate_user(email, password)

                if user:

                    st.session_state["authenticated"] = True
                    st.session_state["current_user"] = user
                    st.session_state["last_activity"] = datetime.now(timezone.utc)

                    st.success("Login successful.")

                    st.rerun()

                else:

                    if is_login_locked(email.strip().lower()):

                        st.error(
                            "Too many failed login attempts. "
                            "Please try again after 15 minutes."
                        )

                    else:

                        st.error(
                            "Invalid email or password."
                        )
            st.divider()

        st.subheader("Email Verification")

        resend_email = st.text_input(
            "Enter your registered email",
            key="resend_verification_email"
        )

        if st.button(
            "Resend Verification Email",
            width="stretch"
        ):

            success, message = resend_verification_email(
                resend_email
            )

            if success:
                st.success(message)
            else:
                st.error(message)

        st.divider()

        st.subheader("Forgot Password?")

        reset_email = st.text_input(
            "Enter your registered email",
            key="password_reset_email"
        )

        if st.button(
            "Send Password Reset Link",
            width="stretch"
        ):

            success, message = request_password_reset(
                reset_email
            )

            if success:
                st.success(message)
            else:
                st.error(message)


    with register_tab:

        st.subheader("Create Your Account")

        with st.form("registration_form"):

            full_name = st.text_input("Full Name")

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
                "Create Account",
                width="stretch"
            )

        # Process registration AFTER form submission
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
                        "You cannot log in until your email is verified."
                    )

                else:
                    st.error(message)

    return False
