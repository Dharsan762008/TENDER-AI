from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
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
from src import phase5_predictive_intelligence as p5
from src import user_workspace


def make_report(
    tender_id: str = "TENDER_P5",
    records: list[dict] | None = None,
    directions: list[dict] | None = None,
) -> dict:
    return {
        "tender_id": tender_id,
        "processing_status": "COMPLETED",
        "advanced_comparison": {"records": records or []},
        "change_direction": directions or [],
    }


def make_historical_records(count: int = 5) -> list[dict]:
    records = []
    for i in range(1, count + 1):
        records.append(
            {
                "tender_id": f"HIST_{i:03d}",
                "change_detection": {"field": "PRE_BID_DATE"},
                "change_direction": {
                    "direction": "ADVANCED" if i % 2 == 0 else "POSTPONED",
                    "difference_hours": -12.0 if i % 2 == 0 else 48.0,
                },
                "semantic_matching": {"original_fields": ["PRE_BID_DATE", "EMD", "ELIGIBILITY"]},
                "verification": {"additional_date_review_required": i == 5},
            }
        )
    return records


class Phase5PredictiveIntelligenceTests(unittest.TestCase):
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
    # RISK DOMAIN SCORING & CONTRACT COMPLIANCE
    # --------------------------------------------------------

    def test_risk_domain_scoring_and_contract_compliance(self) -> None:
        report = make_report(
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "Liquidated damages penalty capped at 5%.",
                    "revised_text": "Liquidated damages penalty capped at 10%.",
                    "revised_page": 6,
                },
                {
                    "change_status": "MODIFIED",
                    "original_text": "EMD INR 2 Lakh.",
                    "revised_text": "EMD INR 5 Lakh.",
                    "revised_page": 2,
                },
            ]
        )
        risk = p5.assess_advanced_tender_risk(report, historical_records=make_historical_records(5))
        self.assertIn("CONTRACT_COMPLIANCE", risk["domain_scores"])
        self.assertIn("EMD", risk["domain_scores"])
        self.assertTrue(risk["historical_comparison"]["available"])
        self.assertEqual(risk["prediction_metadata"]["model_version"], p5.PHASE5_MODEL_VERSION)

    # --------------------------------------------------------
    # ELIGIBILITY ASSESSMENT & MISSING INFO
    # --------------------------------------------------------

    def test_eligibility_assessment_statuses(self) -> None:
        report = make_report(
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "Minimum annual turnover INR 5 Crore.",
                    "revised_text": "Minimum annual turnover INR 10 Crore.",
                    "revised_page": 3,
                }
            ]
        )

        # Missing supplier profile -> INSUFFICIENT_INFORMATION
        no_profile = p5.predict_supplier_eligibility(report, supplier_profile=None)
        self.assertEqual(no_profile["eligibility_status"], "INSUFFICIENT_INFORMATION")
        self.assertTrue(no_profile["missing_information"])

        # Shortfall -> NOT_ELIGIBLE
        failing = p5.predict_supplier_eligibility(
            report,
            supplier_profile={"financial": {"annual_turnover_inr": 40_000_000}},
        )
        self.assertEqual(failing["eligibility_status"], "NOT_ELIGIBLE")
        self.assertTrue(failing["failed_requirements"])

        # Meets requirement -> ELIGIBLE
        passing = p5.predict_supplier_eligibility(
            report,
            supplier_profile={"financial": {"annual_turnover_inr": 150_000_000}},
        )
        self.assertEqual(passing["eligibility_status"], "ELIGIBLE")
        self.assertTrue(passing["passed_requirements"])

    # --------------------------------------------------------
    # FINANCIAL RISK & DEADLINE INTELLIGENCE
    # --------------------------------------------------------

    def test_financial_risk_detection(self) -> None:
        report = make_report(
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "EMD INR 2 Lakh.",
                    "revised_text": "EMD INR 4 Lakh.",
                    "revised_page": 2,
                }
            ]
        )
        risk = p5.assess_advanced_tender_risk(report)
        fin = p5.analyze_financial_risks(
            risk,
            supplier_profile={"financial": {"available_emd_inr": 300_000}},
        )
        self.assertEqual(fin["financial_risk_level"], "HIGH")
        self.assertEqual(fin["findings"][0]["change_percent"], 100.0)
        self.assertIn("shortfall", fin["findings"][0]["supplier_gap_assessment"].lower())

    def test_deadline_sensitivity_and_remaining_hours(self) -> None:
        now = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)
        soon = (now + timedelta(hours=24)).strftime("%d-%m-%Y %H:%M")
        report = make_report(
            directions=[
                {
                    "field": "PRE_BID_DATE",
                    "direction": "POSTPONED",
                    "original_value": "09-01-2027 12:00",
                    "revised_value": soon,
                    "difference_hours": 24,
                }
            ]
        )
        dl = p5.analyze_deadline_intelligence(report, reference_time_utc=now)
        self.assertEqual(dl["compliance_pressure_indicator"], "HIGH")
        self.assertAlmostEqual(dl["min_remaining_preparation_hours"], 24.0, places=1)
        self.assertIn("NOT official tender deadlines", dl["official_deadline_notice"])

    # --------------------------------------------------------
    # HISTORICAL ANALYSIS & ML GUARDS
    # --------------------------------------------------------

    def test_historical_pattern_analysis(self) -> None:
        empty = p5.analyze_historical_tender_patterns([])
        self.assertEqual(empty["status"], "INSUFFICIENT_DATA")

        hist = p5.analyze_historical_tender_patterns(make_historical_records(5))
        self.assertEqual(hist["status"], "LIMITED_HISTORY")
        self.assertEqual(hist["tenders_analyzed"], 5)
        self.assertIn("PRE_BID_DATE", hist["frequently_modified_fields"])
        self.assertIsNotNone(hist["deadline_shift_hours_stats"])

    def test_ml_insufficient_data_imbalance_and_leakage_guards(self) -> None:
        # Insufficient data (5 records)
        res_small = p5.evaluate_ml_readiness_and_models(
            [{"tender_id": f"T{i}", "f1": i, "label": i % 2} for i in range(5)]
        )
        self.assertFalse(res_small["ml_training_enabled"])

        # Class imbalance (38 vs 2)
        imbalanced = [{"tender_id": f"T{i}", "f1": i, "label": 0 if i < 38 else 1} for i in range(40)]
        res_imb = p5.evaluate_ml_readiness_and_models(imbalanced)
        self.assertFalse(res_imb["ml_training_enabled"])
        self.assertIn("imbalance", res_imb["reason"].lower())

        # Data leakage (duplicate tender_id)
        dup_ids = [{"tender_id": "SAME_ID", "f1": i, "label": i % 2} for i in range(40)]
        res_leak = p5.evaluate_ml_readiness_and_models(dup_ids)
        self.assertFalse(res_leak["ml_training_enabled"])
        self.assertIn("leakage", res_leak["reason"].lower())

    def test_ml_pipeline_training_and_evaluation_on_synthetic_valid_dataset(self) -> None:
        samples = [
            {
                "tender_id": f"SYN_{i:03d}",
                "risk_score": float(10 + (i % 20) if i < 20 else 60 + (i % 20)),
                "clause_count": float(2 if i < 20 else 8),
                "label": 0 if i < 20 else 1,
            }
            for i in range(40)
        ]
        res = p5.evaluate_ml_readiness_and_models(
            samples,
            feature_keys=["risk_score", "clause_count"],
            dataset_version="unit-test-synthetic-v1",
        )
        self.assertTrue(res["ml_training_enabled"])
        self.assertEqual(len(res["models_evaluated"]), 4)
        for m in res["models_evaluated"]:
            self.assertIn("accuracy", m)
            self.assertIn("precision_macro", m)
            self.assertIn("recall_macro", m)
            self.assertIn("f1_macro", m)
            self.assertIn("false_positive_rate", m)
            self.assertIn("false_negative_rate", m)
            self.assertIsNotNone(m["roc_auc"])

    def test_fpr_fnr_and_reliability_metrics(self) -> None:
        # y_true = [0, 0, 1, 1], y_pred = [0, 1, 0, 1] -> TN=1, FP=1, FN=1, TP=1
        m = p5.evaluate_prediction_reliability(
            [0, 0, 1, 1],
            [0, 1, 0, 1],
            y_prob=[0.1, 0.7, 0.4, 0.9],
            dataset_version="v1",
            train_sample_count=10,
        )
        self.assertTrue(m["evaluated"])
        self.assertEqual(m["false_positive_rate"], 0.5)
        self.assertEqual(m["false_negative_rate"], 0.5)
        self.assertEqual(m["accuracy"], 0.5)
        self.assertIsNotNone(m["roc_auc"])

    # --------------------------------------------------------
    # XAI, ALERTS & RECOMMENDATIONS
    # --------------------------------------------------------

    def test_advanced_xai_alerts_and_recommendations(self) -> None:
        report = make_report(
            tender_id="T_ALERT",
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "Minimum annual turnover INR 5 Crore.",
                    "revised_text": "Minimum annual turnover INR 10 Crore.",
                    "revised_page": 2,
                }
            ],
            directions=[
                {
                    "field": "PRE_BID_DATE",
                    "direction": "ADVANCED",
                    "original_value": "20-02-2027",
                    "revised_value": "15-02-2027",
                    "difference_hours": -120,
                }
            ],
        )
        bundle = p5.run_phase5_intelligence(
            report,
            supplier_profile={"financial": {"annual_turnover_inr": 50_000_000}},
            historical_records=make_historical_records(5),
        )
        xai = bundle["xai"]
        self.assertIn("what_predicted", xai)
        self.assertIn("why_predicted", xai)
        self.assertIn("influencing_features", xai)
        self.assertIn("what_could_change_prediction", xai)
        self.assertTrue(bundle["alerts"])
        self.assertTrue(bundle["recommendations"])

    # --------------------------------------------------------
    # SECURITY: WORKSPACE ISOLATION & RBAC
    # --------------------------------------------------------

    def test_workspace_isolation_and_rbac(self) -> None:
        ws_a = user_workspace.initialize_user_workspace(self.user_a_id)
        report_a = make_report(
            tender_id="USER_A_P5",
            records=[
                {
                    "change_status": "MODIFIED",
                    "original_text": "EMD INR 2 Lakh.",
                    "revised_text": "EMD INR 5 Lakh USER_A_PRIVATE.",
                    "revised_page": 1,
                }
            ],
        )
        (ws_a["analysis_dir"] / "uploaded_tender_report.json").write_text(
            json.dumps(report_a), encoding="utf-8"
        )

        # Cross-user access blocked.
        with self.assertRaises(PermissionError):
            p5.load_user_phase5_intelligence(self.user_a_id, actor_user_id=self.user_b_id)

        # Owner allowed.
        bundle_a = p5.load_user_phase5_intelligence(self.user_a_id, actor_user_id=self.user_a_id)
        self.assertIsNotNone(bundle_a)
        self.assertEqual(bundle_a["tender_id"], "USER_A_P5")

        # User B sees nothing.
        self.assertIsNone(p5.load_user_phase5_intelligence(self.user_b_id, actor_user_id=self.user_b_id))

        # Admin-only demo overview blocked for normal user.
        with self.assertRaises(PermissionError):
            p5.load_admin_demo_phase5_intelligence(self.user_a_id, base_dir=self.temp_root)

        demo_dir = self.temp_root / "data" / "processed" / "changes"
        demo_dir.mkdir(parents=True, exist_ok=True)
        (demo_dir / "ai_intelligence_report.json").write_text(
            json.dumps(make_historical_records(5)), encoding="utf-8"
        )
        admin_demo = p5.load_admin_demo_phase5_intelligence(self.admin_id, base_dir=self.temp_root)
        self.assertEqual(len(admin_demo["tenders"]), 5)
        self.assertFalse(admin_demo["ml_readiness"]["ml_training_enabled"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
