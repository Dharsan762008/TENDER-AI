# TENDER AI — Phase-3 Advanced AI Intelligence & Predictive Analytics

## 1. Architecture

Phase-3 adds an explainable, evidence-backed decision-support engine in
`src/phase3_ai_intelligence.py` and surfaces it through the **AI Intelligence
Dashboard** page in `app.py` (ASHMORA dark navy/cyan theme).

```text
User Uploaded Report (data/users/<id>/uploads/processed/analysis/uploaded_tender_report.json)
        │
        ▼
  [Phase-1 Workspace Isolation + Phase-2 RBAC / Ownership Check]
        │
        ▼
  run_phase3_intelligence()
   ├── assess_tender_risk()                    → 0–100 score, category, risk factors
   ├── generate_predictive_insights()          → 5 indicators + ML data sufficiency
   ├── analyze_supplier_impact_intelligence()  → readiness + disqualification factors
   ├── generate_intelligent_recommendations()  → evidence-backed prioritized actions
   └── build_xai_explanations()                → clause-linked score contributions
        │
        ▼
  AI Intelligence Dashboard (app.py) — Plotly (optional) or native Streamlit charts
```

## 2. AI Models & Algorithms

- **Deterministic, Explainable Rule-Based Scoring Engine (`3.0.0-baseline`)**:
  Classifies clause changes across 8 domains (Bid Submission Deadline, Pre-Bid
  Meeting, EMD, Eligibility, Turnover/Financial, Technical Specification,
  Document Requirement, Missing/Ambiguous).
- **Data Sufficiency Gate (`check_data_sufficiency`)**:
  Requires at least 30 labeled records and 2 distinct classes before supervised
  ML training is considered justified. Because the current demonstration dataset
  contains only 5 tenders, the engine explicitly operates in
  `RULE_BASED_STATISTICAL_BASELINE` mode instead of training an unreliable model.
- **Model Evaluation (`evaluate_classifier_metrics`)**:
  Uses `scikit-learn` (`precision_score`, `recall_score`, `f1_score`,
  `confusion_matrix`) strictly when valid, equal-length labeled arrays are
  provided. Refuses to fabricate metrics when data is empty or mismatched.

## 3. Risk Scoring Methodology

Each detected change factor contributes:

```text
contribution = min(base_weight × status_multiplier, remaining_domain_cap)
overall_risk_score = min(100.0, sum(domain_totals))
```

### Status Multipliers
- `ADVANCED`: `1.20`
- `REMOVED`: `1.15`
- `ADDED`, `MODIFIED`, `DIFFERENT`: `1.00`
- `REQUIRES_MANUAL_REVIEW`, `MANUAL_REVIEW`, `REVIEW_REQUIRED`: `0.85`
- `NOT_MENTIONED_IN_CORRIGENDUM`, `NOT_FOUND_IN_CORRIGENDUM_TEXT`: `0.75`
- `POSTPONED`: `0.65`
- `UNCHANGED`, `SAME_VALUE`, `METADATA_IGNORED`: `0.00`

### Risk Categories
- `0–24.99`: **Low**
- `25–49.99`: **Medium**
- `50–74.99`: **High**
- `75–100`: **Critical**

Empty, unchanged, or metadata-only reports produce a score of `0.0` (`Low`) with
zero risk factors and zero recommendations.

## 4. Predictive Tender Intelligence

Evaluates five baseline dimensions:
1. **Deadline Sensitivity** (`LOW` / `MEDIUM` / `HIGH`)
2. **Supplier Eligibility Impact** (`LOW` / `MEDIUM` / `HIGH`)
3. **Requirement Complexity** (`LOW` / `MEDIUM` / `HIGH`)
4. **Change Severity** (mapped from 0–100 risk score and category)
5. **Compliance Difficulty** (`LOW` / `MEDIUM` / `HIGH`)

Every insight distinguishes **preliminary baseline indicators** from **verified
facts** and states a qualitative `confidence_basis` instead of meaningless
percentages.

## 5. Explainability (XAI)

Every risk factor and recommendation records:
- **What was detected** (`what_detected`)
- **Why it was detected** (`why_detected`)
- **Supporting clause & page metadata** (`supporting_clause`, `supporting_evidence`)
- **Score contribution** (`score_contribution`, `category_breakdown`)
- **Suggested next action** (`next_action` / `suggested_action`)

## 6. Security & Access Control

- Normal users access **only** their own uploaded tender intelligence via
  `load_user_phase3_intelligence(user_id, actor_user_id=user_id)`, which enforces
  `require_resource_ownership()` and `require_permission(..., "ai_intelligence_reports")`.
- Shared demonstration tender risk overviews are restricted to administrators via
  `load_admin_demo_phase3_intelligence(actor_user_id)` behind
  `require_permission(..., "supplier_digital_twin")`.
- Phase-1 workspace containment and symlink checks remain enforced.

## 7. Data Requirements & Limitations

- Current project dataset has 5 demonstration tenders; supervised ML training is
  intentionally skipped until sufficient labeled data (`>= 30` records, `>= 2`
  classes) exists.
- Absence of a clause from a corrigendum does not prove removal.
- Keyword-based domain routing may miss non-standard phrasing or produce false
  positives; human verification against official tender PDFs is required.
- `plotly` is optional in the current environment; the dashboard uses Plotly
  when installed and falls back cleanly to native Streamlit charts otherwise.

## 8. Testing Results

Run:
```powershell
python -m compileall -q app.py src tests
python -m unittest discover -s tests -p "test_phase3_ai_intelligence.py" -v
python -m unittest discover -s tests -p "test_phase1_security_isolation.py" -v
python -m unittest discover -s tests -p "test_phase2_rbac_security.py" -v
```

*(Exact run results are recorded in the final completion report.)*
