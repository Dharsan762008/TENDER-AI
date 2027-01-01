# TENDER AI — Phase-2 Security Architecture & RBAC Documentation

## 1. Overview

Phase-2 adds centralized Role-Based Access Control (RBAC), server-side session
management and revocation, administrator user management, and immutable
security audit logging on top of the Phase-1 multi-user workspace isolation
architecture.

All authorization decisions follow a **deny-by-default** model and derive user
identity and role exclusively from the SQLite authentication database — never
from frontend widgets or Streamlit session state.

## 2. RBAC Architecture (`src/authentication.py`)

### Roles
- `admin` — Administrator
- `user` — Normal User

Any missing, unknown, or tampered role is rejected and logged.

### Core Functions
- `get_authenticated_user(user_id)` — Fetches fresh, verified, active user identity and role from SQLite.
- `require_authenticated_user(user_id)` — Raises `PermissionError` and logs `UNAUTHORIZED_ACCESS` if invalid/unverified/deactivated/deleted.
- `has_permission(user_id, permission)` — Checks `PERMISSION_MATRIX` against the database-verified role.
- `require_permission(user_id, permission)` — Enforces a permission in backend code; raises `PermissionError` and logs `PERMISSION_DENIED`.
- `require_admin(user_id)` — Enforces administrator role from the database.
- `require_resource_ownership(actor_user_id, owner_user_id, ...)` — Enforces resource ownership across users.
- `get_allowed_navigation_pages(user_id)` — Computes authorized Streamlit sidebar pages from `PERMISSION_MATRIX`.
- `is_page_allowed(user_id, page_name)` / `require_page_access(user_id, page_name)` — Enforces page-level access (deny by default for unknown pages).

## 3. Permission Matrix

| Feature | Administrator | Normal User |
| :--- | :---: | :---: |
| Dashboard | Allowed | Allowed |
| Upload & Compare | Allowed | Allowed |
| Tender Analysis | Allowed | Allowed |
| Supplier Impact | Allowed | Allowed |
| AI Intelligence Reports | Allowed | Allowed |
| Supplier Digital Twin | Allowed | Restricted |
| Shared Smart Action Planner | Allowed | Restricted |
| My Action Planner | Allowed | Allowed |
| User Management | Allowed | Restricted |
| Role Management | Allowed | Restricted |
| Security Audit Dashboard | Allowed | Restricted |
| About Project | Allowed | Allowed |

## 4. Authentication & Session Security

- Server-side sessions are stored in the `user_sessions` table in `data/authentication/users.db` with SHA-256 hashed opaque tokens (`secrets.token_urlsafe(32)`).
- Every session carries a `session_version` bound to the `users.session_version` column and a `role_snapshot`.
- **Timeout:** 30 minutes of inactivity (`SESSION_TIMEOUT_MINUTES = 30`).
- **Validation (`validate_user_session`)** checks:
  - Token exists and is not revoked.
  - Timestamps (`last_activity_at`, `expires_at`) are valid, timezone-aware ISO strings and not in the future.
  - Inactivity window and expiration have not elapsed.
  - `expected_user_id` matches the session owner (prevents account-switch reuse).
  - Account still exists, is email-verified, is active, and has a valid role.
  - `users.session_version` matches the session's version.
- **Revocation:**
  - `logout_user()` revokes the active session token, logs `LOGOUT`, and clears `st.session_state`.
  - Role changes, account deactivation, password reset, and explicit admin revocation increment `session_version` and revoke all active sessions for the target user.
- **Streamlit Session Hardening (`app.py`):**
  - On every rerun, `app.py` calls `require_authenticated_user(...)` and overwrites `st.session_state["current_user"]` with the fresh DB row.
  - Changing the authenticated identity automatically clears cached Digital Twin and upload confirmation keys.

## 5. Administrator User Management

Exposed in the **User Management** page in `app.py` and backed by admin-only functions in `src/authentication.py`:
- `list_users_for_admin(actor_user_id)` — Returns sanitized user records (excludes `password_hash`, `password_salt`, verification tokens, and reset tokens).
- `set_user_role(actor_user_id, target_user_id, new_role)` — Requires `role_management` permission; blocks self-demotion and demotion of the last active verified administrator; revokes active sessions.
- `set_user_active_status(actor_user_id, target_user_id, is_active)` — Requires `user_management` permission; blocks self-deactivation and deactivation of the last active verified administrator; revokes active sessions when deactivating.
- `admin_revoke_user_sessions(actor_user_id, target_user_id)` — Revokes all active sessions for a target user.

## 6. Security Audit Logging (`src/security_audit.py`)

Stored in the `security_audit_log` table in `data/authentication/users.db`.

- **Recorded fields:** `event_id` (UUID), `timestamp_utc`, `actor_user_id`, `event_type`, `target_user_id`, `action_result` (`SUCCESS`, `DENIED`, `FAILED`, `INFO`), `metadata_json`, `prev_hash`, `entry_hash`.
- **Immutability & Tamper Evidence:**
  - SQLite triggers (`trg_audit_no_update`, `trg_audit_no_delete`) abort any `UPDATE` or `DELETE` on `security_audit_log`.
  - Each row is linked to the previous row via a SHA-256 hash chain starting at `0 * 64`.
  - `check_security_audit_integrity(actor_user_id)` verifies the full chain for administrators.
- **Sensitive Data Redaction:** `sanitize_metadata()` recursively redacts keys containing markers such as `password`, `token`, `secret`, `hash`, `salt`, `reset`, `verify`, `cookie`, `credential`, `authorization`, `api_key`, and `app_password`.
- **Safe Failure:** Logging failures never crash authentication flows or leak secrets.

## 7. Security Testing Methodology

- **Phase-2 Suite (`tests/test_phase2_rbac_security.py`):** Tests authentication, RBAC matrix, invalid/tampered roles, session expiration/invalid timestamps/revocation/account switching, admin user management, last-admin & self-lockout protection, audit logging & immutability, backend ownership checks on action plans & supplier evidence, and concurrent session isolation.
- **Phase-1 Regression Suite (`tests/test_phase1_security_isolation.py`):** Verifies all 26 existing workspace, upload, processing, supplier evidence, action plan, path traversal, and concurrency tests remain passing.
- All tests use isolated temporary directories and temporary SQLite databases; production data is never modified.

## 8. Known Limitations

- SQLite triggers prevent accidental or application-level `UPDATE`/`DELETE`, but an attacker with direct filesystem write access to the SQLite file could drop triggers and rewrite the entire hash chain (external WORM/SIEM shipping would mitigate this in a distributed deployment).
- Streamlit runs inside a single Python process; per-user resource checks protect cross-user access, while OS/container-level isolation is recommended for multi-tenant SaaS hosting.
- MFA/2FA, OAuth/SSO, and per-tender fine-grained ACLs are outside the scope of Phase-2.
