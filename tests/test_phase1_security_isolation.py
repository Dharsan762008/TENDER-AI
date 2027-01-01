from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import analyze_uploaded_pair
from src import process_uploaded_pair
from src import segment_uploaded_pair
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
    """Create a real, valid, single-page PDF in memory using PyMuPDF."""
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
                    "revised_text": f"New clause for {marker} requiring certification.",
                    "original_page": None,
                    "revised_page": 1,
                    "reason": f"Added clause marker {marker}",
                }
            ],
        },
        "supplier_impact": [
            {
                "tender_id": f"UPLOADED_{marker}",
                "field": "PRE_BID_DATE",
                "original_value": "01-01-2027",
                "revised_value": "10-01-2027",
                "direction": "POSTPONED",
                "impact_level": "HIGH",
                "recommended_action": f"Verify date update for {marker}.",
                "supplier_impact": f"Impact for {marker}",
                "review_status": "REQUIRES_MANUAL_VERIFICATION",
            }
        ],
    }


def create_temp_auth_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL DEFAULT 'user',
                email_verified INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            "INSERT INTO users (id, full_name, email, role, email_verified) VALUES (1, 'User A', 'a@example.com', 'user', 1)"
        )
        conn.execute(
            "INSERT INTO users (id, full_name, email, role, email_verified) VALUES (2, 'User B', 'b@example.com', 'user', 1)"
        )
        conn.execute(
            "INSERT INTO users (id, full_name, email, role, email_verified) VALUES (3, 'Unverified', 'u@example.com', 'user', 0)"
        )
        conn.commit()


class Phase1SecurityIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self._tmpdir.name).resolve()

        self._patcher = mock.patch.object(
            user_workspace, "BASE_DIR", self.temp_root
        )
        self._patcher.start()

        # Pre-populate simulated legacy demo data to prove isolation.
        self.legacy_upload_dir = self.temp_root / "data" / "raw" / "uploads"
        self.legacy_processed_dir = self.temp_root / "data" / "processed" / "uploads"
        self.legacy_analysis_dir = self.legacy_processed_dir / "analysis"
        self.legacy_evidence_dir = self.temp_root / "data" / "supplier_profiles" / "evidence"
        self.legacy_records_dir = self.temp_root / "data" / "supplier_profiles" / "records"
        for d in (
            self.legacy_upload_dir,
            self.legacy_analysis_dir,
            self.legacy_evidence_dir,
            self.legacy_records_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        (self.legacy_analysis_dir / "semantic_matches.csv").write_text(
            "secret\nLEGACY_ADMIN_ONLY\n", encoding="utf-8"
        )
        (self.legacy_records_dir / "LegacyCorp.json").write_text(
            json.dumps({"supplier": {"company_name": "LegacyCorp"}, "secret": "ADMIN"}),
            encoding="utf-8",
        )

        self.auth_db = self.temp_root / "data" / "authentication" / "users.db"
        create_temp_auth_db(self.auth_db)

    def tearDown(self) -> None:
        self._patcher.stop()
        self._tmpdir.cleanup()

    def _try_create_link(self, link_path: Path, target_path: Path) -> bool:
        """Try creating a symlink or Windows directory junction for escape testing."""
        try:
            os.symlink(target_path, link_path, target_is_directory=target_path.is_dir())
            return True
        except (OSError, NotImplementedError):
            if os.name == "nt" and target_path.is_dir():
                proc = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
                    capture_output=True,
                    text=True,
                )
                return proc.returncode == 0
            return False

    # --------------------------------------------------------
    # WORKSPACE TESTS
    # --------------------------------------------------------

    def test_USER_WORKSPACE_CREATION_PASS(self) -> None:
        ws = user_workspace.initialize_user_workspace("1")
        expected_keys = {
            "root",
            "upload_dir",
            "processed_dir",
            "clause_dir",
            "analysis_dir",
            "supplier_dir",
            "evidence_dir",
            "supplier_records_dir",
            "action_plan_dir",
        }
        self.assertEqual(set(ws.keys()), expected_keys)
        for key, path in ws.items():
            self.assertTrue(path.exists() and path.is_dir(), f"Missing {key}")
            self.assertTrue(path.is_relative_to(self.temp_root / "data" / "users" / "1"))

        health = user_workspace.check_workspace_health("1")
        self.assertTrue(health["healthy"], health)

    def test_USER_ID_VALIDATION_PASS(self) -> None:
        invalid_ids = [
            None,
            True,
            False,
            0,
            -1,
            "",
            "   ",
            " 1",
            "1 ",
            "../admin",
            "..\\admin",
            "a/b",
            "a\\b",
            "user..1",
            "user$1",
            "user\x00id",
            "CON",
            "nul",
            "COM1",
            "LPT9",
            "a" * 65,
            {"id": 1},
        ]
        for bad_id in invalid_ids:
            with self.assertRaises(ValueError, msg=f"Should reject {bad_id!r}"):
                user_workspace.validate_user_id(bad_id)
            with self.assertRaises(ValueError, msg=f"Workspace should reject {bad_id!r}"):
                user_workspace.get_user_workspace(bad_id)

        self.assertEqual(user_workspace.validate_user_id(1), "1")
        self.assertEqual(user_workspace.validate_user_id("user_A-01"), "user_A-01")

    def test_USER_WORKSPACE_ISOLATION_PASS(self) -> None:
        ws_a = user_workspace.initialize_user_workspace("1")
        ws_b = user_workspace.initialize_user_workspace("2")
        self.assertNotEqual(ws_a["root"], ws_b["root"])
        for key in ws_a:
            self.assertFalse(ws_a[key].is_relative_to(ws_b["root"]))
            self.assertFalse(ws_b[key].is_relative_to(ws_a["root"]))

    def test_WORKSPACE_PATH_VALIDATION_PASS(self) -> None:
        ws_a = user_workspace.initialize_user_workspace("1")
        target = user_workspace.resolve_path_within(
            ws_a["upload_dir"], "original_tender.pdf", must_exist=False
        )
        self.assertTrue(target.is_relative_to(ws_a["upload_dir"]))

        with self.assertRaises(ValueError):
            user_workspace.resolve_path_within(ws_a["upload_dir"], ".")
        with self.assertRaises(ValueError):
            user_workspace.resolve_path_within(ws_a["upload_dir"], "")
        with self.assertRaises(ValueError):
            user_workspace.resolve_path_within(
                ws_a["upload_dir"], str(self.legacy_upload_dir / "x.pdf")
            )

    def test_PATH_TRAVERSAL_BLOCK_PASS(self) -> None:
        ws_a = user_workspace.initialize_user_workspace("1")
        ws_b = user_workspace.initialize_user_workspace("2")
        secret_b = ws_b["upload_dir"] / "secret_b.pdf"
        secret_b.write_bytes(make_pdf_bytes("User B secret"))

        for attempt in (
            "../secret.pdf",
            "../../2/uploads/raw/secret_b.pdf",
            "..\\..\\2\\uploads\\raw\\secret_b.pdf",
            str(secret_b),
            "sub/../../secret.pdf",
            "bad\x00.pdf",
        ):
            with self.assertRaises(ValueError, msg=f"Should block {attempt!r}"):
                user_workspace.resolve_path_within(ws_a["upload_dir"], attempt)

        # Link / junction escape test: workspace for user "3" redirected to user "2".
        link_path = self.temp_root / "data" / "users" / "3"
        if self._try_create_link(link_path, ws_b["root"]):
            try:
                with self.assertRaises(ValueError):
                    user_workspace.get_user_workspace("3")
            finally:
                try:
                    if link_path.is_symlink():
                        link_path.unlink()
                    elif os.name == "nt":
                        os.rmdir(link_path)
                except OSError:
                    pass

    # --------------------------------------------------------
    # UPLOAD TESTS
    # --------------------------------------------------------

    def test_UPLOAD_DIR_ISOLATION_PASS(self) -> None:
        ws_a = user_workspace.initialize_user_workspace("1")
        pdf_a = make_pdf_bytes("Tender A confidential content")
        saved = user_workspace.atomic_write_bytes(
            ws_a["upload_dir"] / "original_tender.pdf",
            pdf_a,
            allowed_dir=ws_a["upload_dir"],
        )
        self.assertTrue(saved.is_relative_to(ws_a["upload_dir"]))
        self.assertFalse((self.legacy_upload_dir / "original_tender.pdf").exists())

    def test_CROSS_USER_UPLOAD_ISOLATION_PASS(self) -> None:
        ws_a = user_workspace.initialize_user_workspace("1")
        ws_b = user_workspace.initialize_user_workspace("2")
        pdf_a = make_pdf_bytes("User A tender")
        pdf_b = make_pdf_bytes("User B tender")

        user_workspace.atomic_write_bytes(
            ws_a["upload_dir"] / "original_tender.pdf", pdf_a, allowed_dir=ws_a["upload_dir"]
        )
        user_workspace.atomic_write_bytes(
            ws_b["upload_dir"] / "original_tender.pdf", pdf_b, allowed_dir=ws_b["upload_dir"]
        )

        self.assertNotEqual(
            (ws_a["upload_dir"] / "original_tender.pdf").read_bytes(),
            (ws_b["upload_dir"] / "original_tender.pdf").read_bytes(),
        )
        with self.assertRaises(ValueError):
            user_workspace.atomic_write_bytes(
                ws_b["upload_dir"] / "original_tender.pdf",
                pdf_a,
                allowed_dir=ws_a["upload_dir"],
            )

    def test_INVALID_FILE_BLOCK_PASS(self) -> None:
        for bad_name in ("evil.exe", "script.py", "CON.pdf", "bad\x00.pdf", "..", ".", ""):
            with self.assertRaises(ValueError, msg=f"Should reject {bad_name!r}"):
                user_workspace.sanitize_filename(bad_name, allowed_extensions={".pdf"})

        # Traversal prefixes in browser-supplied names are stripped to a safe basename.
        self.assertEqual(
            user_workspace.sanitize_filename("..\\..\\x.pdf", allowed_extensions={".pdf"}),
            "x.pdf",
        )
        self.assertEqual(
            user_workspace.sanitize_filename(".hidden.pdf", allowed_extensions={".pdf"}),
            "hidden.pdf",
        )

        with self.assertRaises(ValueError):
            supplier_evidence_manager.save_uploaded_evidence(
                [FakeUpload("malware.exe", b"MZ...")], "Acme", user_id="1"
            )
        with self.assertRaises(ValueError):
            supplier_evidence_manager.save_uploaded_evidence(
                [FakeUpload("empty.pdf", b"")], "Acme", user_id="1"
            )
        with self.assertRaises(ValueError):
            supplier_evidence_manager.save_uploaded_evidence(
                [FakeUpload("huge.pdf", b"%PDF-" + b"0" * 1024)],
                "Acme",
                user_id="1",
                max_file_bytes=512,
            )

    def test_UNAUTHORIZED_UPLOAD_BLOCK_PASS(self) -> None:
        with self.assertRaises(ValueError):
            supplier_evidence_manager.save_uploaded_evidence(
                [FakeUpload("doc.pdf", make_pdf_bytes("x"))], "Acme", user_id=None
            )
        with self.assertRaises(ValueError):
            supplier_evidence_manager.save_uploaded_evidence(
                [FakeUpload("doc.pdf", make_pdf_bytes("x"))], "Acme", user_id="../admin"
            )
        with self.assertRaises(PermissionError):
            user_workspace.verify_registered_user("3", db_path=self.auth_db)
        with self.assertRaises(PermissionError):
            user_workspace.verify_registered_user("999", db_path=self.auth_db)

    def test_UPLOAD_OVERWRITE_PROTECTION_PASS(self) -> None:
        v1_bytes = make_pdf_bytes("Version 1")
        v2_bytes = make_pdf_bytes("Version 2")
        first = supplier_evidence_manager.save_uploaded_evidence(
            [FakeUpload("cert.pdf", v1_bytes)], "Acme", user_id="1"
        )
        second = supplier_evidence_manager.save_uploaded_evidence(
            [FakeUpload("cert.pdf", v2_bytes)], "Acme", user_id="1"
        )
        self.assertEqual(first[0]["filename"], "cert.pdf")
        self.assertEqual(second[0]["filename"], "cert_1.pdf")
        self.assertNotEqual(first[0]["sha256"], second[0]["sha256"])

        # Duplicate identical content deduplicates safely without overwriting.
        dup = supplier_evidence_manager.save_uploaded_evidence(
            [FakeUpload("cert_copy.pdf", v1_bytes)], "Acme", user_id="1"
        )
        self.assertEqual(dup[0]["filename"], "cert.pdf")

        # Verify app.py requires explicit overwrite confirmation checkbox.
        app_source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("confirm_replace_tender_pair", app_source)
        self.assertIn("disabled=not confirm_replace", app_source)

    # --------------------------------------------------------
    # PROCESSING TESTS
    # --------------------------------------------------------

    def test_PROCESS_UNAUTHENTICATED_BLOCK_PASS(self) -> None:
        for bad in (None, "", "../1", "CON"):
            with self.assertRaises(ValueError):
                process_uploaded_pair.main(user_id=bad)

    def test_SEGMENT_UNAUTHENTICATED_BLOCK_PASS(self) -> None:
        for bad in (None, "", "../1", "NUL"):
            with self.assertRaises(ValueError):
                segment_uploaded_pair.main(user_id=bad)

    def test_ANALYZE_UNAUTHENTICATED_BLOCK_PASS(self) -> None:
        for bad in (None, "", "../1", "COM1"):
            with self.assertRaises(ValueError):
                analyze_uploaded_pair.main(user_id=bad)

    def test_PROCESSED_DIR_ISOLATION_PASS(self) -> None:
        ws_a = user_workspace.initialize_user_workspace("1")
        ws_b = user_workspace.initialize_user_workspace("2")

        (ws_a["upload_dir"] / "original_tender.pdf").write_bytes(
            make_pdf_bytes("Alpha Original Tender clause for turnover requirement 50 Lakh.")
        )
        (ws_a["upload_dir"] / "revised_corrigendum.pdf").write_bytes(
            make_pdf_bytes("Alpha Revised Corrigendum pre-bid date postponed to 20-02-2027.")
        )
        (ws_b["upload_dir"] / "original_tender.pdf").write_bytes(
            make_pdf_bytes("Beta Original Tender clause for EMD earnest money 10 Lakh.")
        )
        (ws_b["upload_dir"] / "revised_corrigendum.pdf").write_bytes(
            make_pdf_bytes("Beta Revised Corrigendum deadline extended to 25-03-2027.")
        )

        self.assertTrue(process_uploaded_pair.main(user_id="1"))
        self.assertTrue(process_uploaded_pair.main(user_id="2"))

        text_a = (ws_a["processed_dir"] / "original_tender.txt").read_text(encoding="utf-8")
        text_b = (ws_b["processed_dir"] / "original_tender.txt").read_text(encoding="utf-8")
        self.assertIn("Alpha Original", text_a)
        self.assertNotIn("Beta Original", text_a)
        self.assertIn("Beta Original", text_b)
        self.assertNotIn("Alpha Original", text_b)
        self.assertFalse((self.legacy_processed_dir / "original_tender.txt").exists())

    def test_CLAUSE_DIR_ISOLATION_PASS(self) -> None:
        ws_a = user_workspace.initialize_user_workspace("1")
        ws_b = user_workspace.initialize_user_workspace("2")

        (ws_a["processed_dir"] / "original_tender.txt").write_text(
            "--- PAGE 1 ---\n\nAlpha bidder must have minimum annual turnover of 50 Lakh rupees.",
            encoding="utf-8",
        )
        (ws_a["processed_dir"] / "revised_corrigendum.txt").write_text(
            "--- PAGE 1 ---\n\nAlpha revised submission deadline is extended by fifteen days.",
            encoding="utf-8",
        )
        (ws_b["processed_dir"] / "original_tender.txt").write_text(
            "--- PAGE 1 ---\n\nBeta bidder must submit valid GST registration certificate.",
            encoding="utf-8",
        )
        (ws_b["processed_dir"] / "revised_corrigendum.txt").write_text(
            "--- PAGE 1 ---\n\nBeta technical specification revised for hardware performance.",
            encoding="utf-8",
        )

        self.assertTrue(segment_uploaded_pair.main(user_id="1"))
        self.assertTrue(segment_uploaded_pair.main(user_id="2"))

        clauses_a = json.loads(
            (ws_a["clause_dir"] / "original_tender_clauses.json").read_text(encoding="utf-8")
        )
        clauses_b = json.loads(
            (ws_b["clause_dir"] / "original_tender_clauses.json").read_text(encoding="utf-8")
        )
        self.assertIn("Alpha", clauses_a[0]["text"])
        self.assertIn("Beta", clauses_b[0]["text"])
        self.assertFalse((self.legacy_processed_dir / "clauses" / "original_tender_clauses.json").exists())

    def test_ANALYSIS_DIR_ISOLATION_PASS(self) -> None:
        ws_a = user_workspace.initialize_user_workspace("1")
        ws_b = user_workspace.initialize_user_workspace("2")

        analyze_uploaded_pair.save_json("uploaded_tender_report.json", {"owner": "A"}, ws_a["analysis_dir"])
        analyze_uploaded_pair.save_csv("semantic_matches.csv", [{"owner": "A"}], ws_a["analysis_dir"])
        analyze_uploaded_pair.save_json("uploaded_tender_report.json", {"owner": "B"}, ws_b["analysis_dir"])
        analyze_uploaded_pair.save_csv("semantic_matches.csv", [{"owner": "B"}], ws_b["analysis_dir"])

        self.assertEqual(
            json.loads((ws_a["analysis_dir"] / "uploaded_tender_report.json").read_text("utf-8"))["owner"],
            "A",
        )
        self.assertEqual(
            json.loads((ws_b["analysis_dir"] / "uploaded_tender_report.json").read_text("utf-8"))["owner"],
            "B",
        )
        # Legacy CSV must remain untouched.
        self.assertIn(
            "LEGACY_ADMIN_ONLY",
            (self.legacy_analysis_dir / "semantic_matches.csv").read_text("utf-8"),
        )
        # Traversal filename rejected by save_json / save_csv.
        with self.assertRaises(ValueError):
            analyze_uploaded_pair.save_json("../escape.json", {"bad": True}, ws_a["analysis_dir"])
        with self.assertRaises(ValueError):
            analyze_uploaded_pair.save_csv("../escape.csv", [{"bad": True}], ws_a["analysis_dir"])

        # Verify app.py CSV downloads are bound to csv_download_dir (not raw UPLOAD_ANALYSIS_DIR).
        app_source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
        self.assertNotIn("file_path = UPLOAD_ANALYSIS_DIR / filename", app_source)
        self.assertIn("if (is_admin and using_legacy_uploaded_report)", app_source)

    # --------------------------------------------------------
    # SUPPLIER TESTS
    # --------------------------------------------------------

    def test_SUPPLIER_STORAGE_ISOLATION_PASS(self) -> None:
        # No silent fallback to legacy directories when user_id is None.
        with self.assertRaises(ValueError):
            supplier_evidence_manager.get_storage_directories(None)
        with self.assertRaises(ValueError):
            supplier_evidence_manager.load_supplier_profile_record("LegacyCorp", None)

        profile_a = {"supplier": {"company_name": "SharedName"}, "owner": "A", "evidence": {}}
        profile_b = {"supplier": {"company_name": "SharedName"}, "owner": "B", "evidence": {}}
        supplier_evidence_manager.save_supplier_profile_record(profile_a, user_id="1")
        supplier_evidence_manager.save_supplier_profile_record(profile_b, user_id="2")

        self.assertEqual(
            supplier_evidence_manager.load_supplier_profile_record("SharedName", user_id="1")["owner"],
            "A",
        )
        self.assertEqual(
            supplier_evidence_manager.load_supplier_profile_record("SharedName", user_id="2")["owner"],
            "B",
        )
        self.assertIsNone(
            supplier_evidence_manager.load_supplier_profile_record("LegacyCorp", user_id="1")
        )

    def test_SUPPLIER_PATH_TRAVERSAL_BLOCK_PASS(self) -> None:
        saved = supplier_evidence_manager.save_uploaded_evidence(
            [FakeUpload("../../evil.pdf", make_pdf_bytes("safe"))],
            "../../Acme Corp",
            user_id="1",
        )
        ws_a = user_workspace.get_user_workspace("1")
        full_path = (self.temp_root / saved[0]["path"]).resolve()
        self.assertTrue(full_path.is_relative_to(ws_a["evidence_dir"]))

        self.assertEqual(
            supplier_evidence_manager.verify_evidence_integrity(
                {"path": "../../data/supplier_profiles/records/LegacyCorp.json", "sha256": "abc"},
                user_id="1",
            ),
            "FILE_NOT_FOUND",
        )
        self.assertEqual(
            supplier_evidence_manager.verify_evidence_integrity(
                {"path": str(full_path), "sha256": saved[0]["sha256"]},
                user_id="1",
            ),
            "FILE_NOT_FOUND",
        )

    def test_EVIDENCE_OWNER_ACCESS_PASS(self) -> None:
        saved = supplier_evidence_manager.save_uploaded_evidence(
            [FakeUpload("iso_cert.pdf", make_pdf_bytes("ISO 9001 certificate"))],
            "Acme",
            user_id="1",
        )
        doc = saved[0]
        self.assertEqual(
            supplier_evidence_manager.verify_evidence_integrity(doc, user_id="1"),
            "INTEGRITY_OK",
        )
        self.assertIsNotNone(supplier_evidence_manager.resolve_user_evidence_file(doc, user_id="1"))

    def test_EVIDENCE_CROSS_USER_BLOCK_PASS(self) -> None:
        saved_b = supplier_evidence_manager.save_uploaded_evidence(
            [FakeUpload("b_secret.pdf", make_pdf_bytes("User B evidence"))],
            "BetaCorp",
            user_id="2",
        )
        doc_b = saved_b[0]

        self.assertEqual(
            supplier_evidence_manager.verify_evidence_integrity(doc_b, user_id="1"),
            "FILE_NOT_FOUND",
        )
        self.assertIsNone(supplier_evidence_manager.resolve_user_evidence_file(doc_b, user_id="1"))

        profile_a = {
            "supplier": {"company_name": "AlphaCorp"},
            "evidence": {
                "pending_documents": [
                    {
                        "filename": "old.pdf",
                        "path": "",
                        "sha256": "",
                        "status": "PENDING",
                    }
                ],
                "verified_documents": [],
                "rejected_documents": [],
            },
        }
        with self.assertRaises(ValueError):
            supplier_evidence_manager.record_evidence_renewal(
                profile_a, "old.pdf", dict(doc_b), user_id="1"
            )
        with self.assertRaises(ValueError):
            profile_a["evidence"]["pending_documents"][0] = dict(doc_b)
            supplier_evidence_manager.verify_evidence_document(
                profile_a, doc_b["filename"], "VERIFIED", user_id="1"
            )

    def test_EVIDENCE_TAMPERING_DETECTION_PASS(self) -> None:
        saved = supplier_evidence_manager.save_uploaded_evidence(
            [FakeUpload("tax.pdf", make_pdf_bytes("Original tax document"))],
            "Acme",
            user_id="1",
        )
        doc = saved[0]
        full_path = self.temp_root / doc["path"]
        full_path.write_bytes(make_pdf_bytes("TAMPERED tax document"))
        self.assertEqual(
            supplier_evidence_manager.verify_evidence_integrity(doc, user_id="1"),
            "INTEGRITY_FAILED",
        )

    # --------------------------------------------------------
    # ACTION PLAN TESTS
    # --------------------------------------------------------

    def test_ACTION_PLAN_ISOLATION_PASS(self) -> None:
        tasks_a = user_action_planner.get_user_action_plan("1", make_sample_report("USER_A"))
        tasks_b = user_action_planner.get_user_action_plan("2", make_sample_report("USER_B"))
        self.assertTrue(any("USER_A" in t["description"] for t in tasks_a))
        self.assertFalse(any("USER_B" in t["description"] for t in tasks_a))
        self.assertTrue(any("USER_B" in t["description"] for t in tasks_b))
        self.assertFalse(any("USER_A" in t["description"] for t in tasks_b))

    def test_OWNER_TASK_UPDATE_PASS(self) -> None:
        tasks_a = user_action_planner.get_user_action_plan("1", make_sample_report("OWNER_OK"))
        task_id = tasks_a[0]["task_id"]
        self.assertTrue(user_action_planner.update_user_action_status("1", task_id, "COMPLETED"))
        refreshed = user_action_planner.get_user_action_plan("1", make_sample_report("OWNER_OK"))
        status_map = {t["task_id"]: t["task_status"] for t in refreshed}
        self.assertEqual(status_map[task_id], "COMPLETED")

    def test_CROSS_USER_TASK_UPDATE_BLOCK_PASS(self) -> None:
        tasks_a = user_action_planner.get_user_action_plan("1", make_sample_report("ONLY_A"))
        tasks_b = user_action_planner.get_user_action_plan("2", make_sample_report("ONLY_B"))
        task_a_id = tasks_a[0]["task_id"]
        task_b_id = tasks_b[0]["task_id"]
        self.assertNotEqual(task_a_id, task_b_id)

        with self.assertRaises(ValueError):
            user_action_planner.update_user_action_status("2", task_a_id, "COMPLETED")
        with self.assertRaises(ValueError):
            user_action_planner.update_user_action_status("1", task_b_id, "COMPLETED")

        # Corrupted tracking JSON must raise instead of silently wiping statuses.
        ws_a = user_workspace.get_user_workspace("1")
        (ws_a["action_plan_dir"] / "action_tracking.json").write_text("{corrupt", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            user_action_planner.update_user_action_status("1", task_a_id, "IN_PROGRESS")

    # --------------------------------------------------------
    # CONCURRENT ACCESS TESTS
    # --------------------------------------------------------

    def test_CONCURRENT_USER_WORKSPACE_ISOLATION_PASS(self) -> None:
        def user_workflow(uid: str) -> tuple[str, str, str]:
            ws = user_workspace.initialize_user_workspace(uid)
            marker = f"MARKER_USER_{uid}"
            pdf_bytes = make_pdf_bytes(f"{marker} tender document content for clause test.")
            user_workspace.atomic_write_bytes(
                ws["upload_dir"] / "original_tender.pdf", pdf_bytes, allowed_dir=ws["upload_dir"]
            )
            user_workspace.atomic_write_bytes(
                ws["upload_dir"] / "revised_corrigendum.pdf", pdf_bytes, allowed_dir=ws["upload_dir"]
            )
            assert process_uploaded_pair.main(user_id=uid)
            assert segment_uploaded_pair.main(user_id=uid)

            report = make_sample_report(marker)
            analyze_uploaded_pair.save_json("uploaded_tender_report.json", report, ws["analysis_dir"])
            tasks = user_action_planner.get_user_action_plan(uid, report)
            user_action_planner.update_user_action_status(uid, tasks[0]["task_id"], "COMPLETED")

            extracted = (ws["processed_dir"] / "original_tender.txt").read_text("utf-8")
            saved_report = json.loads(
                (ws["analysis_dir"] / "uploaded_tender_report.json").read_text("utf-8")
            )
            return uid, extracted, saved_report["tender_id"]

        user_ids = [str(i) for i in range(10, 16)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(user_workflow, user_ids))

        for uid, extracted, tender_id in results:
            self.assertIn(f"MARKER_USER_{uid}", extracted)
            self.assertEqual(tender_id, f"UPLOADED_MARKER_USER_{uid}")
            for other in user_ids:
                if other != uid:
                    self.assertNotIn(f"MARKER_USER_{other}", extracted)

    def test_CONCURRENT_FILE_WRITE_SAFETY_PASS(self) -> None:
        ws = user_workspace.initialize_user_workspace("1")
        report = make_sample_report("RACE")
        tasks = user_action_planner.get_user_action_plan("1", report)
        all_task_ids = [t["task_id"] for t in tasks]
        self.assertGreaterEqual(len(all_task_ids), 2)

        def update_one(idx: int) -> None:
            task_id = all_task_ids[idx % len(all_task_ids)]
            status = ["PENDING", "IN_PROGRESS", "COMPLETED"][idx % 3]
            user_action_planner.update_user_action_status("1", task_id, status)

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(update_one, range(24)))

        tracking_path = ws["action_plan_dir"] / "action_tracking.json"
        tracking = json.loads(tracking_path.read_text("utf-8"))
        self.assertIsInstance(tracking, dict)
        for tid in all_task_ids:
            self.assertIn(tracking[tid], {"PENDING", "IN_PROGRESS", "COMPLETED"})

        # Workspace lifecycle: storage usage & temp cleanup.
        stale_tmp = ws["upload_dir"] / ".stale.tmp"
        stale_tmp.write_text("partial", encoding="utf-8")
        old_time = 1000.0
        os.utime(stale_tmp, (old_time, old_time))
        removed = user_workspace.cleanup_workspace_temp_files("1", max_age_seconds=60.0)
        self.assertEqual(removed, 1)
        usage = user_workspace.get_workspace_storage_usage("1")
        self.assertGreater(usage["total_bytes"], 0)
        self.assertGreater(usage["file_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
