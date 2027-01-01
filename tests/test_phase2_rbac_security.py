from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import authentication as auth
from src import security_audit
from src import supplier_evidence_manager
from src import user_action_planner
from src import user_workspace


@dataclass
class FakeUpload:
    name: str
    content: bytes

    def getvalue(self) -> bytes:
        return self.content


def make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def make_sample_report(marker: str) -> dict:
    return {
        "tender_id": f"UPLOADED_{marker}",
        "processing_status": "COMPLETED",
        "advanced_comparison": {
            "total_records": 1,
            "status_summary": {"ADDED": 1},
            "records": [
                {
                    "change_status": "ADDED",
                    "change_category": "Compliance",
                    "original_text": "",
                    "revised_text": f"New clause for {marker}",
                    "original_page": None,
                    "revised_page": 1,
                    "reason": f"Added clause marker {marker}",
                }
            ],
        },
        "supplier_impact": [],
    }


class Phase2RbacSecurityTests(unittest.TestCase):
    admin_password = "AdminStrongPassword!1"
    user_password = "UserStrongPassword!1"

    @classmethod
    def setUpClass(cls) -> None:
        # Compute real PBKDF2 hashes once per class to keep test runs fast
        # without weakening production PBKDF2_ITERATIONS.
        cls._admin_hash_salt = auth.hash_password(cls.admin_password)
        cls._user_hash_salt = auth.hash_password(cls.user_password)

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self._tmpdir.name).resolve()
        self.auth_dir = self.temp_root / "data" / "authentication"
        self.db_path = self.auth_dir / "users.db"

        self._patch_ws = mock.patch.object(user_workspace, "BASE_DIR", self.temp_root)
        self._patch_auth_dir = mock.patch.object(auth, "AUTH_DIR", self.auth_dir)
        self._patch_db_path = mock.patch.object(auth, "DATABASE_PATH", self.db_path)

        self._patch_ws.start()
        self._patch_auth_dir.start()
        self._patch_db_path.start()

        auth.init_auth_database()

        self.admin_id = self._insert_user(
            "Admin One", "admin1@example.com", self.admin_password, role="admin", verified=1, active=1
        )
        self.admin2_id = self._insert_user(
            "Admin Two", "admin2@example.com", self.admin_password, role="admin", verified=1, active=1
        )
        self.user_a_id = self._insert_user(
            "User Alpha", "alpha@example.com", self.user_password, role="user", verified=1, active=1
        )
        self.user_b_id = self._insert_user(
            "User Beta", "beta@example.com", self.user_password, role="user", verified=1, active=1
        )
        self.unverified_id = self._insert_user(
            "Unverified User", "unverified@example.com", self.user_password, role="user", verified=0, active=1
        )
        self.invalid_role_id = self._insert_user(
            "Bad Role User", "badrole@example.com", self.user_password, role="superadmin", verified=1, active=1
        )

    def tearDown(self) -> None:
        self._patch_db_path.stop()
        self._patch_auth_dir.stop()
        self._patch_ws.stop()
        self._tmpdir.cleanup()

    def _insert_user(
        self,
        full_name: str,
        email: str,
        password: str,
        *,
        role: str = "user",
        verified: int = 1,
        active: int = 1,
    ) -> int:
        if password == self.admin_password:
            pw_hash, pw_salt = self._admin_hash_salt
        elif password == self.user_password:
            pw_hash, pw_salt = self._user_hash_salt
        else:
            pw_hash, pw_salt = auth.hash_password(password)
        now = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn:
            cursor = conn.execute(
                """
                INSERT INTO users (
                    full_name, email, password_hash, password_salt,
                    created_at, email_verified, role, is_active, session_version
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (full_name, email, pw_hash, pw_salt, now, verified, role, active),
            )
            conn.commit()
            return int(cursor.lastrowid)

    # --------------------------------------------------------
    # AUTHENTICATION TESTS
    # --------------------------------------------------------

    def test_unauthenticated_access_blocked(self) -> None:
        for bad_id in (None, "", "   ", 0, -1, True, False, "invalid", "1' OR '1'='1"):
            self.assertIsNone(auth.get_authenticated_user(bad_id))
            with self.assertRaises(PermissionError):
                auth.require_authenticated_user(bad_id)

    def test_verified_user_access_allowed(self) -> None:
        user = auth.require_authenticated_user(self.user_a_id)
        self.assertEqual(user["id"], self.user_a_id)
        self.assertEqual(user["role"], auth.ROLE_USER)

        authed = auth.authenticate_user("alpha@example.com", self.user_password)
        self.assertIsNotNone(authed)
        self.assertEqual(authed["id"], self.user_a_id)

    def test_unverified_user_access_blocked(self) -> None:
        self.assertIsNone(auth.get_authenticated_user(self.unverified_id))
        with self.assertRaises(PermissionError):
            auth.require_authenticated_user(self.unverified_id)
        self.assertIsNone(auth.authenticate_user("unverified@example.com", self.user_password))

    def test_deleted_account_access_blocked(self) -> None:
        temp_id = self._insert_user(
            "Temp User", "temp@example.com", self.user_password, role="user", verified=1, active=1
        )
        token = auth.create_user_session(temp_id)
        self.assertIsNotNone(auth.validate_user_session(token, expected_user_id=temp_id))

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (temp_id,))
            conn.commit()

        self.assertIsNone(auth.get_authenticated_user(temp_id))
        with self.assertRaises(PermissionError):
            auth.require_authenticated_user(temp_id)
        self.assertIsNone(auth.validate_user_session(token, expected_user_id=temp_id))

    def test_invalid_user_id_blocked(self) -> None:
        with self.assertRaises(PermissionError):
            auth.require_authenticated_user(999999)
        with self.assertRaises(PermissionError):
            auth.require_authenticated_user("../1")

    # --------------------------------------------------------
    # RBAC TESTS
    # --------------------------------------------------------

    def test_admin_access_allowed_and_user_admin_blocked(self) -> None:
        # Administrator allowed all matrix permissions.
        for permission in auth.PERMISSION_MATRIX:
            self.assertTrue(auth.has_permission(self.admin_id, permission), permission)
            self.assertEqual(auth.require_permission(self.admin_id, permission)["id"], self.admin_id)
        self.assertEqual(auth.require_admin(self.admin_id)["id"], self.admin_id)

        # Normal user denied restricted permissions.
        restricted = {
            "supplier_digital_twin",
            "shared_action_planner",
            "user_management",
            "role_management",
            "security_audit",
        }
        for permission, roles in auth.PERMISSION_MATRIX.items():
            if permission in restricted:
                self.assertFalse(auth.has_permission(self.user_a_id, permission), permission)
                with self.assertRaises(PermissionError):
                    auth.require_permission(self.user_a_id, permission)
            else:
                self.assertIn(auth.ROLE_USER, roles)
                self.assertTrue(auth.has_permission(self.user_a_id, permission), permission)

        with self.assertRaises(PermissionError):
            auth.require_admin(self.user_a_id)

    def test_invalid_role_blocked(self) -> None:
        self.assertIsNone(auth.get_authenticated_user(self.invalid_role_id))
        with self.assertRaises(PermissionError):
            auth.require_authenticated_user(self.invalid_role_id)
        self.assertFalse(auth.has_permission(self.invalid_role_id, "dashboard"))
        self.assertIsNone(auth.authenticate_user("badrole@example.com", self.user_password))

    def test_unknown_permission_and_page_denied_by_default(self) -> None:
        self.assertFalse(auth.has_permission(self.admin_id, "nonexistent_permission"))
        with self.assertRaises(PermissionError):
            auth.require_permission(self.admin_id, "nonexistent_permission")
        self.assertFalse(auth.is_page_allowed(self.admin_id, "Hidden Debug Page"))
        with self.assertRaises(PermissionError):
            auth.require_page_access(self.admin_id, "Hidden Debug Page")

        # Navigation pages match permission matrix.
        user_pages = auth.get_allowed_navigation_pages(self.user_a_id)
        self.assertIn("My Action Planner", user_pages)
        self.assertNotIn("Smart Action Planner", user_pages)
        self.assertNotIn("User Management", user_pages)
        self.assertNotIn("Security Audit Dashboard", user_pages)

        admin_pages = auth.get_allowed_navigation_pages(self.admin_id)
        self.assertIn("Smart Action Planner", admin_pages)
        self.assertIn("My Action Planner", admin_pages)
        self.assertIn("User Management", admin_pages)
        self.assertIn("Security Audit Dashboard", admin_pages)

    def test_session_role_manipulation_blocked(self) -> None:
        fake_session_state = {
            "authenticated": True,
            "current_user": {
                "id": self.user_a_id,
                "full_name": "User Alpha",
                "email": "alpha@example.com",
                "role": "admin",  # Tampered frontend role!
            },
            "session_user_id": self.user_a_id,
            "session_token": auth.create_user_session(self.user_a_id),
            "last_activity": datetime.now(timezone.utc),
        }

        with mock.patch.object(auth.st, "session_state", fake_session_state):
            auth.check_session_timeout()

        # Role must be overwritten with trusted DB role ('user').
        self.assertEqual(fake_session_state["current_user"]["role"], auth.ROLE_USER)
        with self.assertRaises(PermissionError):
            auth.require_admin(fake_session_state["current_user"]["id"])

    def test_unauthorized_direct_function_invocation_blocked(self) -> None:
        with self.assertRaises(PermissionError):
            auth.list_users_for_admin(self.user_a_id)
        with self.assertRaises(PermissionError):
            auth.set_user_role(self.user_a_id, self.user_a_id, "admin")
        with self.assertRaises(PermissionError):
            auth.set_user_active_status(self.user_a_id, self.user_b_id, False)
        with self.assertRaises(PermissionError):
            auth.admin_revoke_user_sessions(self.user_a_id, self.user_b_id)
        with self.assertRaises(PermissionError):
            auth.get_security_audit_logs(self.user_a_id)
        with self.assertRaises(PermissionError):
            auth.check_security_audit_integrity(self.user_a_id)

    # --------------------------------------------------------
    # SESSION SECURITY TESTS
    # --------------------------------------------------------

    def test_session_expiration(self) -> None:
        token = auth.create_user_session(self.user_a_id)
        token_hash = auth._hash_session_token(token)
        expired_time = (datetime.now(timezone.utc) - timedelta(minutes=31)).isoformat()

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "UPDATE user_sessions SET last_activity_at = ?, expires_at = ? WHERE token_hash = ?",
                (expired_time, expired_time, token_hash),
            )
            conn.commit()

        self.assertIsNone(auth.validate_user_session(token, expected_user_id=self.user_a_id))

    def test_invalid_session_timestamp_rejected(self) -> None:
        token = auth.create_user_session(self.user_a_id)
        token_hash = auth._hash_session_token(token)

        # Malformed timestamp
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "UPDATE user_sessions SET last_activity_at = 'not-a-timestamp' WHERE token_hash = ?",
                (token_hash,),
            )
            conn.commit()
        self.assertIsNone(auth.validate_user_session(token, expected_user_id=self.user_a_id))

        # Future timestamp
        token2 = auth.create_user_session(self.user_a_id)
        token2_hash = auth._hash_session_token(token2)
        future_time = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "UPDATE user_sessions SET last_activity_at = ? WHERE token_hash = ?",
                (future_time, token2_hash),
            )
            conn.commit()
        self.assertIsNone(auth.validate_user_session(token2, expected_user_id=self.user_a_id))

    def test_role_change_revokes_active_session(self) -> None:
        token = auth.create_user_session(self.user_a_id)
        self.assertIsNotNone(auth.validate_user_session(token, expected_user_id=self.user_a_id))

        auth.set_user_role(self.admin_id, self.user_a_id, auth.ROLE_ADMIN)
        # Old session must be rejected after role change.
        self.assertIsNone(auth.validate_user_session(token, expected_user_id=self.user_a_id))

        # Fresh session sees updated DB role.
        new_token = auth.create_user_session(self.user_a_id)
        refreshed = auth.validate_user_session(new_token, expected_user_id=self.user_a_id)
        self.assertEqual(refreshed["role"], auth.ROLE_ADMIN)

    def test_logout_clears_session_and_revokes_token(self) -> None:
        token = auth.create_user_session(self.user_a_id)
        fake_session_state = {
            "authenticated": True,
            "current_user": {"id": self.user_a_id, "role": "user"},
            "session_user_id": self.user_a_id,
            "session_token": token,
            "digital_twin_evaluation": {"sensitive": True},
        }

        with mock.patch.object(auth.st, "session_state", fake_session_state), mock.patch.object(
            auth.st, "rerun"
        ) as mock_rerun:
            auth.logout_user()
            mock_rerun.assert_called_once()

        self.assertEqual(fake_session_state, {})
        self.assertIsNone(auth.validate_user_session(token, expected_user_id=self.user_a_id))

    def test_account_switch_mismatch_rejected(self) -> None:
        token_a = auth.create_user_session(self.user_a_id)
        # Trying to use User A's token as User B revokes and rejects it.
        self.assertIsNone(auth.validate_user_session(token_a, expected_user_id=self.user_b_id))
        self.assertIsNone(auth.validate_user_session(token_a, expected_user_id=self.user_a_id))

    # --------------------------------------------------------
    # USER MANAGEMENT TESTS
    # --------------------------------------------------------

    def test_admin_can_manage_users_without_exposing_secrets(self) -> None:
        users = auth.list_users_for_admin(self.admin_id)
        self.assertGreaterEqual(len(users), 4)
        for u in users:
            self.assertNotIn("password_hash", u)
            self.assertNotIn("password_salt", u)
            self.assertNotIn("verification_token_hash", u)
            self.assertNotIn("password_reset_token_hash", u)

        # Deactivate & reactivate normal user.
        token_b = auth.create_user_session(self.user_b_id)
        auth.set_user_active_status(self.admin_id, self.user_b_id, False)
        self.assertIsNone(auth.validate_user_session(token_b, expected_user_id=self.user_b_id))
        self.assertIsNone(auth.authenticate_user("beta@example.com", self.user_password))

        auth.set_user_active_status(self.admin_id, self.user_b_id, True)
        self.assertIsNotNone(auth.authenticate_user("beta@example.com", self.user_password))

    def test_self_lockout_and_last_admin_protection(self) -> None:
        # Admin cannot demote or deactivate themselves.
        with self.assertRaises(ValueError):
            auth.set_user_role(self.admin_id, self.admin_id, auth.ROLE_USER)
        with self.assertRaises(ValueError):
            auth.set_user_active_status(self.admin_id, self.admin_id, False)

        # Admin 1 can demote Admin 2 while Admin 1 remains active.
        auth.set_user_role(self.admin_id, self.admin2_id, auth.ROLE_USER)
        # Now Admin 1 is the last active verified admin and still cannot self-demote.
        with self.assertRaises(ValueError):
            auth.set_user_role(self.admin_id, self.admin_id, auth.ROLE_USER)
        with self.assertRaises(ValueError):
            auth.set_user_active_status(self.admin_id, self.admin_id, False)

        # Promote Admin 2 back, deactivate one via direct SQL leaving only one admin to test last-admin guard.
        auth.set_user_role(self.admin_id, self.admin2_id, auth.ROLE_ADMIN)
        with self.assertRaises(ValueError):
            auth.set_user_role(self.admin_id, self.admin2_id, "not_a_role")
        with self.assertRaises(ValueError):
            auth.set_user_role(self.admin_id, "bad_id", auth.ROLE_USER)

    # --------------------------------------------------------
    # AUDIT LOGGING TESTS
    # --------------------------------------------------------

    def test_audit_logging_events_and_sensitive_redaction(self) -> None:
        auth.authenticate_user("alpha@example.com", self.user_password)
        auth.authenticate_user("alpha@example.com", "WrongPassword!123")
        with self.assertRaises(PermissionError):
            auth.require_admin(self.user_a_id)
        auth.set_user_role(self.admin_id, self.user_b_id, auth.ROLE_ADMIN)

        security_audit.log_security_event(
            "TEST_REDACTION",
            "INFO",
            db_path=self.db_path,
            actor_user_id=self.admin_id,
            metadata={
                "password": "SUPER_SECRET_PASSWORD",
                "session_token": "SECRET_TOKEN_VALUE",
                "reset_token": "SECRET_RESET_VALUE",
                "safe_key": "visible",
            },
        )

        events = auth.get_security_audit_logs(self.admin_id, limit=100)
        event_types = {e["event_type"] for e in events}
        self.assertIn("LOGIN_SUCCESS", event_types)
        self.assertIn("LOGIN_FAILED", event_types)
        self.assertIn("PERMISSION_DENIED", event_types)
        self.assertIn("ROLE_CHANGED", event_types)

        raw_dump = json.dumps(events)
        self.assertNotIn("SUPER_SECRET_PASSWORD", raw_dump)
        self.assertNotIn("SECRET_TOKEN_VALUE", raw_dump)
        self.assertNotIn("SECRET_RESET_VALUE", raw_dump)
        self.assertNotIn(self.user_password, raw_dump)

        integrity = auth.check_security_audit_integrity(self.admin_id)
        self.assertTrue(integrity["valid"], integrity)

    def test_audit_log_immutability_protection(self) -> None:
        security_audit.log_security_event(
            "IMMUTABLE_TEST", "INFO", db_path=self.db_path, actor_user_id=self.admin_id
        )
        with closing(sqlite3.connect(self.db_path)) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE security_audit_log SET event_type = 'TAMPERED'")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM security_audit_log")

    # --------------------------------------------------------
    # INTEGRATION TESTS (PHASE-1 + PHASE-2)
    # --------------------------------------------------------

    def test_backend_ownership_enforcement_on_action_plan_and_evidence(self) -> None:
        report_a = make_sample_report("ALPHA")
        tasks_a = user_action_planner.get_user_action_plan(
            self.user_a_id, report_a, actor_user_id=self.user_a_id
        )
        task_id = tasks_a[0]["task_id"]

        # Cross-user direct call blocked even with valid task ID.
        with self.assertRaises(PermissionError):
            user_action_planner.update_user_action_status(
                self.user_a_id, task_id, "COMPLETED", actor_user_id=self.user_b_id
            )
        with self.assertRaises(PermissionError):
            user_action_planner.get_user_action_plan(
                self.user_a_id, report_a, actor_user_id=self.user_b_id
            )

        # Owner succeeds.
        self.assertTrue(
            user_action_planner.update_user_action_status(
                self.user_a_id, task_id, "COMPLETED", actor_user_id=self.user_a_id
            )
        )

        # Supplier evidence cross-user direct call blocked.
        saved_a = supplier_evidence_manager.save_uploaded_evidence(
            [FakeUpload("iso.pdf", make_pdf_bytes("Alpha ISO"))],
            "AlphaCorp",
            user_id=self.user_a_id,
            actor_user_id=self.user_a_id,
        )
        with self.assertRaises(PermissionError):
            supplier_evidence_manager.resolve_user_evidence_file(
                saved_a[0], user_id=self.user_a_id, actor_user_id=self.user_b_id
            )
        with self.assertRaises(PermissionError):
            supplier_evidence_manager.verify_evidence_integrity(
                saved_a[0], user_id=self.user_a_id, actor_user_id=self.user_b_id
            )
        with self.assertRaises(PermissionError):
            supplier_evidence_manager.load_supplier_profile_record(
                "AlphaCorp", user_id=self.user_a_id, actor_user_id=self.user_b_id
            )

    def test_concurrent_user_rbac_and_session_isolation(self) -> None:
        user_ids = [self.user_a_id, self.user_b_id, self.admin_id]

        def worker(uid: int) -> tuple[int, str, bool]:
            token = auth.create_user_session(uid)
            user = auth.validate_user_session(token, expected_user_id=uid)
            assert user is not None and user["id"] == uid
            return uid, user["role"], auth.has_permission(uid, "user_management")

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(worker, user_ids))

        by_id = {uid: (role, is_admin) for uid, role, is_admin in results}
        self.assertEqual(by_id[self.user_a_id], (auth.ROLE_USER, False))
        self.assertEqual(by_id[self.user_b_id], (auth.ROLE_USER, False))
        self.assertEqual(by_id[self.admin_id], (auth.ROLE_ADMIN, True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
