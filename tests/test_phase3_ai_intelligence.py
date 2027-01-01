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

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import authentication as auth
from src import phase3_ai_intelligence as p3
from src import user_workspace


def make_report(
    tender_id: str = "TENDER_TEST",
    records: list[dict] | None = None,
    directions: list[dict] | None = None,
) -> dict:
    return {
        "tender_id": tender_id,
        "processing_status": "COMPLETED",
        "advanced_comparison": {
            "records": records or [],
        },
        "change_direction": directions or [],
    }


class Phase3AiIntelligenceTests(unittest.TestCase):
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
    # RISK SCORING & CATEGORIZATION
    # --------------------------------------------------------

    def test_risk_score_calculation_and_bounds(self) -> None:
        report = make_report(
            records=[
                {
                    "change_status": "MODIFIED",
                    "change_category": "Financial",
                    "original_text": "EMD amount is INR 5 Lakh.",
                    "revised_text": "Revised EMD amount is INR 10 Lakh and annual turnover 50 Crore.",
                    "original_page": 2,
                    "revised_page": 3,
                    "reason": "EMD and turnover modified",
                },
                {
                    "change_status": "ADDED",
                    "change_category": "Technical",
                    "original_text": "",
                    "revised_text": "New technical specification and SLA warranty requirement added.",
                    "revised_page": 4,
                    "reason": "Added technical clause",
                },
            ],
            directions=[
                {
                    "field": "PRE_BID_DATE",
                    "direction": "ADVANCED",
                    "original_value": "20-02-2027",
                    "revised_value": "10-02-2027",
                    "difference_hours": -240,
                }
            ],
        )

        assessment = p3.assess_tender_risk(report)
        self.assertGreater(assessment["overall_risk_score"], 0)
        self.assertLessEqual(assessment["overall_risk_score"], 100)
        self.assertIn(assessment["risk_category"], {"Low", "Medium", "High", "Critical"})
        self.assertGreaterEqual(assessment["total_risk_factors"], 3)
        self.assertEqual(assessment["prediction_metadata"]["model_version"], p3.MODEL_VERSION)

    def test_risk_categorization_thresholds(self) -> None:
        self.assertEqual(p3.categorize_risk_score(0), "Low")
        self.assertEqual(p3.categorize_risk_score(24.9), "Low")
        self.assertEqual(p3.categorize_risk_score(25), "Medium")
        self.assertEqual(p3.categorize_risk_score(49.9), "Medium")
        self.assertEqual(p3.categorize_risk_score(50), "High")
        self.assertEqual(p3.categorize_risk_score(74.9), "High")
        self.assertEqual(p3.categorize_risk_score(75), "Critical")
        self.assertEqual(p3.categorize_risk_score(100), "Critical")

        with self.assertRaises(ValueError):
            p3.categorize_risk_score("high")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            p3.categorize_risk_score(True)

    def test_empty_or_unchanged_report_produces_no_unsupported_risk(self) -> None:
        report = make_report(
            records=[
                {
                    "change_status": "UNCHANGED",
                    "original_text": "EMD amount is INR 5 Lakh.",
                    "revised_text": "EMD amount is INR 5 Lakh.",
                },
                {
                    "change_status": "METADATA_IGNORED",
                    "original_text": "Page 1 of 10",
                    "revised_text": "Page 1 of 12",
                },
            ]
        )
        assessment = p3.assess_tender_risk(report)
        self.assertEqual(assessment["overall_risk_score"], 0.0)
        self.assertEqual(assessment["risk_category"], "Low")
        self.assertEqual(assessment["risk_factors"], [])
        self.assertEqual(p3.generate_intelligent_recommendations(assessment), [])

    # --------------------------------------------------------
    # DOMAIN DETECTION (DEADLINE, EMD, ELIGIBILITY, MISSING)
    # --------------------------------------------------------

    def test_deadline_change_detection_and_sensitivity(self) -> None:
        report = make_report(
            directions=[
                {
                    "field": "PRE_BID_DATE",
                    "direction": "ADVANCED",
                    "original_value": "25-02-2027",
                    "revised_value": "15-02-2027",
                    "difference_hours": -240,
                }
            ]
        )
        bundle = p3.run_phase3_intelligence(report)
        domains = {f["domain"] for f in bundle["risk_assessment"]["risk_factors"]}
        self.assertIn("PRE_BID_DEADLINE", domains)
        self.assertEqual(bundle["predictive_insights"]["deadline_sensitivity"]["level"], "HIGH")

    def test_emd_change_detection(self) -> None:
        report = make_report(
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "Earnest money deposit (EMD) INR 2 Lakh.",
                    "revised_text": "Earnest money deposit (EMD) INR 6 Lakh.",
                    "revised_page": 2,
                }
            ]
        )
        bundle = p3.run_phase3_intelligence(report)
        domains = {f["domain"] for f in bundle["risk_assessment"]["risk_factors"]}
        self.assertIn("EMD", domains)
        self.assertEqual(bundle["supplier_impact"]["summary_counts"]["financial_qualification_risks"], 1)

    def test_eligibility_impact_and_disqualification_detection(self) -> None:
        report = make_report(
            records=[
                {
                    "change_status": "ADDED",
                    "original_text": "",
                    "revised_text": "Bidder must meet new ISO eligibility qualification criteria.",
                    "revised_page": 5,
                }
            ]
        )
        bundle = p3.run_phase3_intelligence(
            report,
            supplier_profile={"evidence": {"rejected_documents": [{"filename": "bad.pdf"}]}},
        )
        self.assertGreaterEqual(bundle["supplier_impact"]["summary_counts"]["eligibility_changes"], 1)
        self.assertGreaterEqual(
            bundle["supplier_impact"]["summary_counts"]["potential_disqualification_factors"], 1
        )
        self.assertEqual(bundle["supplier_impact"]["compliance_readiness"], "HIGH_RISK_OF_NON_COMPLIANCE")

    def test_missing_requirement_detection(self) -> None:
        report = make_report(
            records=[
                {
                    "change_status": "NOT_MENTIONED_IN_CORRIGENDUM",
                    "original_text": "Arbitrary clause without specific keywords.",
                    "revised_text": "",
                    "original_page": 7,
                }
            ]
        )
        assessment = p3.assess_tender_risk(report)
        self.assertEqual(assessment["total_risk_factors"], 1)
        factor = assessment["risk_factors"][0]
        self.assertEqual(factor["domain"], "MISSING_OR_AMBIGUOUS")
        self.assertIn("does not prove removal", factor["why_detected"])

    # --------------------------------------------------------
    # XAI, RECOMMENDATIONS, DATA SUFFICIENCY & EVALUATION
    # --------------------------------------------------------

    def test_prediction_explanation_and_recommendations(self) -> None:
        report = make_report(
            tender_id="TENDER_XAI_01",
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "Annual turnover 5 Crore required.",
                    "revised_text": "Annual turnover 15 Crore and GST certificate required.",
                    "revised_page": 3,
                }
            ],
        )
        bundle = p3.run_phase3_intelligence(report)
        xai = bundle["xai"]
        self.assertGreater(len(xai["factor_explanations"]), 0)
        for exp in xai["factor_explanations"]:
            self.assertTrue(exp["what_detected"])
            self.assertTrue(exp["why_detected"])
            self.assertTrue(exp["supporting_clause"])
            self.assertTrue(exp["next_action"])
            self.assertFalse(exp["verified_fact"])

        recs = bundle["recommendations"]
        self.assertGreater(len(recs), 0)
        for rec in recs:
            self.assertEqual(rec["related_tender"], "TENDER_XAI_01")
            self.assertTrue(rec["priority"])
            self.assertTrue(rec["reason"])
            self.assertTrue(rec["suggested_action"])
            self.assertTrue(rec["related_clause"])

    def test_insufficient_data_handling(self) -> None:
        small_dataset = [{"label": "HIGH"} for _ in range(5)]
        status = p3.check_data_sufficiency(small_dataset, label_key="label")
        self.assertFalse(status["sufficient_for_ml"])
        self.assertEqual(status["recommended_mode"], "RULE_BASED_STATISTICAL_BASELINE")

        single_class = [{"label": "HIGH"} for _ in range(40)]
        status_single = p3.check_data_sufficiency(single_class, label_key="label")
        self.assertFalse(status_single["sufficient_for_ml"])

        enough = [{"label": "HIGH"} for _ in range(20)] + [{"label": "LOW"} for _ in range(20)]
        status_ok = p3.check_data_sufficiency(enough, label_key="label")
        self.assertTrue(status_ok["sufficient_for_ml"])

    def test_model_evaluation_metrics(self) -> None:
        invalid = p3.evaluate_classifier_metrics([], [])
        self.assertFalse(invalid["evaluated"])

        mismatch = p3.evaluate_classifier_metrics(["A"], ["A", "B"])
        self.assertFalse(mismatch["evaluated"])

        valid = p3.evaluate_classifier_metrics(
            ["HIGH", "LOW", "HIGH", "LOW"],
            ["HIGH", "LOW", "LOW", "LOW"],
        )
        self.assertTrue(valid["evaluated"])
        self.assertEqual(valid["sample_count"], 4)
        self.assertIn("precision_macro", valid)
        self.assertIn("recall_macro", valid)
        self.assertIn("f1_macro", valid)
        self.assertEqual(len(valid["confusion_matrix"]), 2)

    def test_invalid_input_handling(self) -> None:
        for bad in (None, [], "invalid", 123):
            with self.assertRaises(ValueError):
                p3.assess_tender_risk(bad)  # type: ignore[arg-type]

    # --------------------------------------------------------
    # SECURITY: WORKSPACE ISOLATION & RBAC
    # --------------------------------------------------------

    def test_workspace_isolation_and_rbac_restrictions(self) -> None:
        ws_a = user_workspace.initialize_user_workspace(self.user_a_id)
        ws_b = user_workspace.initialize_user_workspace(self.user_b_id)

        report_a = make_report(
            tender_id="USER_A_PRIVATE",
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "EMD INR 1 Lakh",
                    "revised_text": "EMD INR 5 Lakh for USER_A_SECRET",
                    "revised_page": 1,
                }
            ],
        )
        report_b = make_report(
            tender_id="USER_B_PRIVATE",
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "Technical SLA 99%",
                    "revised_text": "Technical SLA 99.9% for USER_B_SECRET",
                    "revised_page": 1,
                }
            ],
        )

        (ws_a["analysis_dir"] / "uploaded_tender_report.json").write_text(
            json.dumps(report_a), encoding="utf-8"
        )
        (ws_b["analysis_dir"] / "uploaded_tender_report.json").write_text(
            json.dumps(report_b), encoding="utf-8"
        )

        bundle_a = p3.load_user_phase3_intelligence(self.user_a_id, actor_user_id=self.user_a_id)
        self.assertIsNotNone(bundle_a)
        self.assertEqual(bundle_a["tender_id"], "USER_A_PRIVATE")
        self.assertNotIn("USER_B_SECRET", json.dumps(bundle_a))

        # Cross-user access blocked.
        with self.assertRaises(PermissionError):
            p3.load_user_phase3_intelligence(self.user_a_id, actor_user_id=self.user_b_id)

        # Demo tenders overview restricted to admin.
        demo_dir = self.temp_root / "data" / "processed" / "changes"
        demo_dir.mkdir(parents=True, exist_ok=True)
        (demo_dir / "ai_intelligence_report.json").write_text(
            json.dumps(
                [
                    {
                        "tender_id": "DEMO_001",
                        "change_direction": {"direction": "ADVANCED", "difference_hours": -48},
                    }
                ]
            ),
            encoding="utf-8",
        )

        with self.assertRaises(PermissionError):
            p3.load_admin_demo_phase3_intelligence(self.user_a_id, base_dir=self.temp_root)

        admin_demo = p3.load_admin_demo_phase3_intelligence(self.admin_id, base_dir=self.temp_root)
        self.assertEqual(len(admin_demo), 1)
        self.assertEqual(admin_demo[0]["tender_id"], "DEMO_001")


if __name__ == "__main__":
    unittest.main(verbosity=2)
