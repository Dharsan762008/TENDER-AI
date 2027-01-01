from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw
import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import authentication as auth
from src import phase4_document_intelligence as p4
from src import user_workspace


def make_pdf(path: Path, pages_text: list[str]) -> Path:
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page()
        page.insert_text((50, 60), text, fontsize=11)
    doc.save(path)
    doc.close()
    return path


def make_image_only_pdf(path: Path) -> Path:
    img = Image.new("RGB", (400, 200), color="white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((40, 40, 360, 160), outline="black", width=2)
    draw.text((60, 90), "SCANNED SAMPLE", fill="black")
    buf_path = path.with_suffix(".png")
    img.save(buf_path)

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(50, 50, 450, 250), filename=str(buf_path))
    doc.save(path)
    doc.close()
    buf_path.unlink(missing_ok=True)
    return path


def make_table_pdf(path: Path, rows_per_page: list[list[list[str]]]) -> Path:
    doc = pymupdf.open()
    for rows in rows_per_page:
        page = doc.new_page()
        x0, y0 = 50, 80
        col_w, row_h = 160, 28
        for r_idx, row in enumerate(rows):
            for c_idx, cell in enumerate(row):
                rect = pymupdf.Rect(
                    x0 + c_idx * col_w,
                    y0 + r_idx * row_h,
                    x0 + (c_idx + 1) * col_w,
                    y0 + (r_idx + 1) * row_h,
                )
                page.draw_rect(rect, color=(0, 0, 0), width=1)
                if cell:
                    page.insert_text((rect.x0 + 6, rect.y0 + 18), cell, fontsize=10)
    doc.save(path)
    doc.close()
    return path


class Phase4DocumentIntelligenceTests(unittest.TestCase):
    admin_password = "AdminStrongPassword!1"
    user_password = "UserStrongPassword!1"

    @classmethod
    def setUpClass(cls) -> None:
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
        self.admin_id = self._insert_user("Admin", "admin@example.com", "admin")
        self.user_a_id = self._insert_user("User A", "a@example.com", "user")
        self.user_b_id = self._insert_user("User B", "b@example.com", "user")

    def tearDown(self) -> None:
        self._patch_db_path.stop()
        self._patch_auth_dir.stop()
        self._patch_ws.stop()
        self._tmpdir.cleanup()

    def _insert_user(self, name: str, email: str, role: str) -> int:
        pw_hash, pw_salt = self._admin_hash_salt if role == "admin" else self._user_hash_salt
        now = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn:
            cur = conn.execute(
                """
                INSERT INTO users (
                    full_name, email, password_hash, password_salt,
                    created_at, email_verified, role, is_active, session_version
                )
                VALUES (?, ?, ?, ?, ?, 1, ?, 1, 1)
                """,
                (name, email, pw_hash, pw_salt, now, role),
            )
            conn.commit()
            return int(cur.lastrowid)

    # --------------------------------------------------------
    # PDF PROCESSING
    # --------------------------------------------------------

    def test_pdf_text_and_multipage_extraction(self) -> None:
        pdf_path = make_pdf(
            self.temp_root / "multi.pdf",
            [
                "HEADER CORP\n\n1. Eligibility Requirement\nBidder must have 5 years experience.\n\nFOOTER 1",
                "HEADER CORP\n\n2. Financial Condition\nAnnual turnover must be INR 50 Crore.\n\nFOOTER 1",
            ],
        )
        result = p4.extract_pdf_intelligence(pdf_path, enable_ocr=False)
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["metadata"]["page_count"], 2)
        self.assertEqual(len(result["pages"]), 2)
        self.assertEqual(result["pages"][0]["page_number"], 1)
        self.assertEqual(result["pages"][1]["page_number"], 2)
        self.assertGreaterEqual(len(result["clauses"]), 2)

    def test_empty_and_corrupted_pdf_handling(self) -> None:
        empty_file = self.temp_root / "empty.pdf"
        empty_file.write_bytes(b"")
        res_empty = p4.extract_pdf_intelligence(empty_file, enable_ocr=False)
        self.assertEqual(res_empty["status"], "EMPTY_FILE")

        corrupt_file = self.temp_root / "corrupt.pdf"
        corrupt_file.write_bytes(b"not a real pdf payload")
        res_corrupt = p4.extract_pdf_intelligence(corrupt_file, enable_ocr=False)
        self.assertEqual(res_corrupt["status"], "CORRUPTED")
        quality = p4.build_document_quality_report(res_corrupt)
        self.assertEqual(quality["quality_score"], 0.0)
        self.assertTrue(quality["manual_review_required"])

    # --------------------------------------------------------
    # OCR INTELLIGENCE
    # --------------------------------------------------------

    def test_scanned_page_detection_and_missing_tesseract(self) -> None:
        pdf_path = make_image_only_pdf(self.temp_root / "scanned.pdf")
        with mock.patch.object(
            p4,
            "check_tesseract_availability",
            return_value={
                "available": False,
                "binary_path": None,
                "languages": [],
                "reason": "Tesseract not installed",
            },
        ):
            result = p4.extract_pdf_intelligence(pdf_path, enable_ocr=True)

        self.assertEqual(result["status"], "COMPLETED")
        page = result["pages"][0]
        self.assertTrue(page["is_scanned_candidate"])
        self.assertTrue(page["manual_review_required"])
        self.assertEqual(page["ocr_result"]["status"], "TESSERACT_UNAVAILABLE")
        self.assertEqual(page["ocr_result"]["text"], "")

    def test_image_preprocessing_pipeline(self) -> None:
        img = Image.new("RGB", (200, 100), color="white")
        draw = ImageDraw.Draw(img)
        draw.text((20, 40), "TENDER 2027", fill="black")
        prep = p4.preprocess_image_for_ocr(img)
        self.assertEqual(prep["image"].mode, "L")
        arr = np.asarray(prep["image"])
        self.assertTrue(set(np.unique(arr)).issubset({0, 255}))
        self.assertIn("otsu_thresholding", prep["preprocessing_steps"])

    def test_low_confidence_ocr_warning(self) -> None:
        img = Image.new("RGB", (100, 50), color="white")
        fake_pytesseract = mock.MagicMock()
        fake_pytesseract.Output.DICT = "dict"
        fake_pytesseract.image_to_data.return_value = {
            "text": ["blurry", "word"],
            "conf": ["25", "30"],
        }
        with mock.patch.object(
            p4,
            "check_tesseract_availability",
            return_value={"available": True, "binary_path": "tesseract", "languages": ["eng"], "reason": "ok"},
        ), mock.patch.dict(sys.modules, {"pytesseract": fake_pytesseract}):
            res = p4.run_tesseract_ocr(img, lang="eng", low_confidence_threshold=60.0)

        self.assertEqual(res["status"], "LOW_QUALITY")
        self.assertTrue(res["low_confidence_warning"])
        self.assertTrue(res["manual_review_required"])

    # --------------------------------------------------------
    # TABLE EXTRACTION
    # --------------------------------------------------------

    def test_table_extraction_headers_multipage_and_missing_cells(self) -> None:
        rows_p1 = [
            ["Item", "Qty", "EMD Amount"],
            ["Server", "10", "INR 5 Lakh"],
            ["Switch", "", "INR 2 Lakh"],
        ]
        rows_p2 = [
            ["Item", "Qty", "EMD Amount"],
            ["Router", "5", "INR 1 Lakh"],
        ]
        pdf_path = make_table_pdf(self.temp_root / "tables.pdf", [rows_p1, rows_p2])
        extracted = p4.extract_tables_from_pdf(pdf_path)
        self.assertGreaterEqual(len(extracted["tables"]), 1)
        tbl = extracted["tables"][0]
        self.assertEqual(tbl["column_count"], 3)
        self.assertEqual(tbl["table_domain"], "EMD_AND_FEES")
        self.assertGreaterEqual(tbl["empty_cell_count"], 1)
        self.assertTrue(tbl["continued_across_pages"])

    # --------------------------------------------------------
    # CLAUSE INTELLIGENCE
    # --------------------------------------------------------

    def test_clause_hierarchy_classification_duplicates_and_similarity(self) -> None:
        pages = [
            {
                "page_number": 1,
                "extraction_method": "PYMUPDF_TEXT",
                "body_blocks": [
                    "FINANCIAL REQUIREMENTS",
                    "1. Financial qualification criteria apply to all bidders.",
                    "1.1 Annual turnover shall be at least INR 25 Crore.",
                    "1.2 Earnest money deposit (EMD) must be submitted before deadline.",
                    "1.1 Annual turnover shall be at least INR 25 Crore.",
                ],
            }
        ]
        clauses = p4.extract_clauses_with_hierarchy(pages, document_name="sample.pdf")
        by_num = [c for c in clauses if c["clause_number"] == "1.1"]
        self.assertEqual(len(by_num), 2)
        self.assertEqual(by_num[0]["parent_clause_number"], "1")
        self.assertEqual(by_num[0]["kind"], "SUBCLAUSE")
        self.assertEqual(by_num[0]["clause_type"], "Financial Condition")
        self.assertIsNotNone(by_num[1]["duplicate_of"])

        sim = p4.compute_clause_similarity(
            "Bidder must submit valid GST certificate.",
            "Bidder must submit a valid GST certificate.",
        )
        self.assertGreater(sim, 0.9)

    # --------------------------------------------------------
    # MULTI-LEVEL COMPARISON
    # --------------------------------------------------------

    def test_multilevel_document_comparison(self) -> None:
        orig_doc = {
            "pages": [{"page_number": 1}, {"page_number": 2}],
            "headings": [{"text": "FINANCIAL"}],
            "clauses": [
                {
                    "clause_id": "C1",
                    "page_number": 1,
                    "clause_type": "Financial Condition",
                    "text": "Pre-bid submission deadline is 10-02-2027 with EMD INR 5 Lakh.",
                },
                {
                    "clause_id": "C2",
                    "page_number": 1,
                    "clause_type": "Eligibility Requirement",
                    "text": "Bidder must hold valid ISO 9001 certification for three years.",
                },
                {
                    "clause_id": "C3",
                    "page_number": 2,
                    "clause_type": "General Requirement",
                    "text": "Unique legacy clause only in original document.",
                },
            ],
            "tables": [
                {
                    "table_domain": "EMD_AND_FEES",
                    "page_number": 1,
                    "headers": ["Fee", "Amount"],
                    "rows": [["EMD", "5 Lakh"]],
                    "column_count": 2,
                }
            ],
        }
        rev_doc = {
            "pages": [{"page_number": 1}, {"page_number": 2}],
            "headings": [{"text": "FINANCIAL"}, {"text": "TECHNICAL"}],
            "clauses": [
                {
                    "clause_id": "R1",
                    "page_number": 1,
                    "clause_type": "Financial Condition",
                    "text": "Pre-bid submission deadline is 15-02-2027 with EMD INR 8 Lakh.",
                },
                {
                    "clause_id": "R2",
                    "page_number": 2,
                    "clause_type": "Eligibility Requirement",
                    "text": "Bidder must hold valid ISO 9001 certification for three years.",
                },
                {
                    "clause_id": "R3",
                    "page_number": 2,
                    "clause_type": "Technical Specification",
                    "text": "New uptime SLA requirement of 99.9 percent applies.",
                },
            ],
            "tables": [
                {
                    "table_domain": "EMD_AND_FEES",
                    "page_number": 1,
                    "headers": ["Fee", "Amount"],
                    "rows": [["EMD", "8 Lakh"]],
                    "column_count": 2,
                }
            ],
        }

        comp = p4.compare_documents_multilevel(orig_doc, rev_doc)
        statuses = comp["clause_level"]["status_summary"]
        self.assertIn("MODIFIED", statuses)
        self.assertIn("MOVED", statuses)
        self.assertIn("ADDED", statuses)
        self.assertIn("NOT_MENTIONED_IN_CORRIGENDUM", statuses)
        self.assertEqual(comp["table_level"]["diffs"][0]["status"], "MODIFIED")
        self.assertEqual(
            comp["table_level"]["diffs"][0]["changed_cells"][0]["revised_value"], "8 Lakh"
        )

    # --------------------------------------------------------
    # EXPORTS
    # --------------------------------------------------------

    def test_structured_exports_csv_and_excel_graceful(self) -> None:
        clauses = [
            {
                "clause_id": "CLS-1",
                "source_document": "orig.pdf",
                "page_number": 1,
                "page_span": [1, 1],
                "clause_number": "1",
                "parent_clause_number": None,
                "kind": "MAIN_CLAUSE",
                "clause_type": "Financial Condition",
                "extraction_method": "PYMUPDF_TEXT",
                "duplicate_of": None,
                "text": "EMD INR 5 Lakh.",
            }
        ]
        csv_bytes = p4.export_clauses_csv_bytes(clauses, tender_id="T1")
        self.assertIn(b"CLS-1", csv_bytes)
        self.assertIn(b"T1", csv_bytes)

        excel_bytes, msg = p4.export_excel_bytes({"Clauses": __import__("pandas").DataFrame(clauses)})
        if excel_bytes is None:
            self.assertIn("openpyxl", msg)

    # --------------------------------------------------------
    # SECURITY: WORKSPACE ISOLATION & RBAC
    # --------------------------------------------------------

    def test_workspace_isolation_and_rbac_on_phase4_pipeline(self) -> None:
        ws_a = user_workspace.initialize_user_workspace(self.user_a_id)
        make_pdf(
            ws_a["upload_dir"] / "original_tender.pdf",
            ["1. Financial Condition\nUSER_A_ORIGINAL EMD INR 5 Lakh."],
        )
        make_pdf(
            ws_a["upload_dir"] / "revised_corrigendum.pdf",
            ["1. Financial Condition\nUSER_A_REVISED EMD INR 7 Lakh."],
        )

        # Cross-user execution and loading blocked.
        with self.assertRaises(PermissionError):
            p4.run_user_phase4_pipeline(self.user_a_id, actor_user_id=self.user_b_id, enable_ocr=False)
        with self.assertRaises(PermissionError):
            p4.load_user_phase4_intelligence(self.user_a_id, actor_user_id=self.user_b_id)

        # Owner succeeds and output stays strictly in User A's workspace.
        bundle = p4.run_user_phase4_pipeline(self.user_a_id, actor_user_id=self.user_a_id, enable_ocr=False)
        self.assertEqual(bundle["original_document"]["status"], "COMPLETED")
        saved_path = ws_a["analysis_dir"] / "phase4_document_intelligence.json"
        self.assertTrue(saved_path.exists())

        loaded = p4.load_user_phase4_intelligence(self.user_a_id, actor_user_id=self.user_a_id)
        self.assertIsNotNone(loaded)
        self.assertIn("USER_A_ORIGINAL", json.dumps(loaded))

        # User B has no Phase-4 output.
        self.assertIsNone(p4.load_user_phase4_intelligence(self.user_b_id, actor_user_id=self.user_b_id))


if __name__ == "__main__":
    unittest.main(verbosity=2)
