# TENDER AI — Phase-5 Advanced Predictive AI & Risk Intelligence

## 1. Architecture

Phase-5 extends the existing Phase-3 engine (`src/phase3_ai_intelligence.py`) via
`src/phase5_predictive_intelligence.py` without duplicating risk scoring,
explainability, or recommendation logic. Results are surfaced in the upgraded
**AI Intelligence Dashboard** in `app.py`.

## 2. Risk Prediction Improvements
- Calls `p3.assess_tender_risk()` as its core scoring baseline.
- Adds the `CONTRACT_COMPLIANCE` risk domain (penalty, liquidated damages,
  termination, arbitration, force majeure, indemnity, jurisdiction).
- Exposes per-domain score breakdowns (`domain_scores`).
- Adds descriptive historical mean comparison (`historical_comparison`) when at
  least 3 historical records exist.

## 3. Supplier Eligibility Prediction
`predict_supplier_eligibility()` evaluates supplied supplier evidence
conservatively across turnover, EMD liquidity, ISO/certifications, experience,
documentation, and technical specs, returning one of:
- `ELIGIBLE`
- `POTENTIALLY_ELIGIBLE`
- `NOT_ELIGIBLE`
- `INSUFFICIENT_INFORMATION`
- `MANUAL_REVIEW_REQUIRED`

Never declares a supplier eligible without supporting evidence.

## 4. Financial Risk Intelligence
`analyze_financial_risks()` extracts explicit INR amounts (rupees, lakhs,
crores), calculates percentage threshold deltas, and computes supplier
surplus/shortfall only when actual supplier financials are provided.

## 5. Deadline Prediction Intelligence
`analyze_deadline_intelligence()` separates **observed deadline changes** from
**baseline pressure indicators** (`LOW` / `MEDIUM` / `HIGH`) and computes
`remaining_preparation_hours` relative to UTC reference time. Clearly states
that indicators are not official tender deadlines.

## 6. Historical Analysis
`analyze_historical_tender_patterns()` summarizes actual historical records
(frequently modified fields, direction counts, deadline shift min/max/mean/median,
additional review counts). Marks `< 30` records as `LIMITED_HISTORY` and empty
datasets as `INSUFFICIENT_DATA`.

## 7. ML Model Selection & Evaluation Framework
`evaluate_ml_readiness_and_models()` enforces three strict gates before training
`LogisticRegression`, `DecisionTree`, `RandomForest`, and `GradientBoosting`:
1. Minimum sample threshold (`>= 30` labeled records, `>= 2` classes).
2. Class balance (`>= 5` samples per class).
3. Data leakage prevention (rejects duplicate `tender_id` values).

Because the current demonstration dataset contains only 5 tenders with a single
label outcome, ML training is intentionally disabled in production mode and the
engine retains the transparent rule-based baseline (`5.0.0-baseline`).

`evaluate_prediction_reliability()` computes `accuracy`, `precision_macro`,
`recall_macro`, `f1_macro`, `confusion_matrix`, `false_positive_rate`,
`false_negative_rate`, and binary `roc_auc` against independent test data.

## 8. Advanced Explainable AI & Risk Alerts
- `build_advanced_xai()` adds `what_predicted`, `why_predicted`,
  `influencing_features`, `missing_evidence`, and
  `what_could_change_prediction`.
- `generate_risk_alerts()` produces deduplicated, evidence-backed alerts for
  critical/high changes, eligibility failures, financial shortfalls, and
  approaching deadlines.

## 9. Security & Isolation
- `load_user_phase5_intelligence()` enforces `require_resource_ownership()` and
  `require_permission(..., "ai_intelligence_reports")`.
- `load_admin_demo_phase5_intelligence()` enforces
  `require_permission(..., "supplier_digital_twin")`.
- User workspaces and historical datasets remain strictly isolated.

## 10. Testing Results
Verified with `.\.venv314\Scripts\python.exe`:
- `test_phase5_predictive_intelligence.py`
- `test_phase1_security_isolation.py`
- `test_phase2_rbac_security.py`
- `test_phase3_ai_intelligence.py`
- `test_phase4_document_intelligence.py`
