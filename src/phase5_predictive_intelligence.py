from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from src import authentication as auth
from src import phase3_ai_intelligence as p3
from src import user_workspace


PHASE5_MODEL_VERSION = "5.0.0-baseline"
DATASET_SCHEMA_VERSION = "5.0"
MIN_CLASS_SAMPLES = 5

ELIGIBILITY_STATUSES = frozenset(
    {
        "ELIGIBLE",
        "POTENTIALLY_ELIGIBLE",
        "NOT_ELIGIBLE",
        "INSUFFICIENT_INFORMATION",
        "MANUAL_REVIEW_REQUIRED",
    }
)

CONTRACT_KEYWORDS = (
    "penalty",
    "liquidated damages",
    "termination",
    "arbitration",
    "force majeure",
    "indemnity",
    "jurisdiction",
    "governing law",
    "contract",
)

CURRENCY_AMOUNT_RE = re.compile(
    r"(?:INR|Rs\.?|₹)\s*(\d+(?:,\d+)*(?:\.\d+)?)\s*(crore|cr|lakh|lakhs)?",
    re.IGNORECASE,
)

DATE_STR_RE = re.compile(r"\b(\d{1,2})[-/\.](\d{1,2})[-/\.](\d{4})(?:\s+(\d{1,2}):(\d{2}))?\b")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat()


def _make_id(prefix: str, payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return f"{prefix}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:10].upper()}"


def _parse_amount_inr(text: str) -> float | None:
    """Parse first explicit INR amount into base rupees without fabricating values."""
    match = CURRENCY_AMOUNT_RE.search(str(text or ""))
    if not match:
        return None
    try:
        value = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = (match.group(2) or "").lower()
    if unit in {"crore", "cr"}:
        return value * 10_000_000.0
    if unit in {"lakh", "lakhs"}:
        return value * 100_000.0
    return value


def _parse_date_utc(text: str) -> datetime | None:
    match = DATE_STR_RE.search(str(text or ""))
    if not match:
        return None
    try:
        day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        hour = int(match.group(4)) if match.group(4) else 0
        minute = int(match.group(5)) if match.group(5) else 0
        return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
    except ValueError:
        return None


# ============================================================
# 1. ADVANCED TENDER RISK INTELLIGENCE (EXTENDS PHASE-3)
# ============================================================

def assess_advanced_tender_risk(
    tender_report: dict[str, Any],
    *,
    historical_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extend Phase-3 risk scoring with contract compliance and historical comparison."""
    base_risk = p3.assess_tender_risk(tender_report)
    factors = list(base_risk["risk_factors"])
    domain_scores: dict[str, float] = {}

    for f in factors:
        domain = f["domain"]
        domain_scores[domain] = round(domain_scores.get(domain, 0.0) + float(f["score_contribution"]), 2)

    # Detect contract compliance clauses not covered by Phase-3 base domains.
    advanced_records = (tender_report.get("advanced_comparison") or {}).get("records", [])
    if isinstance(advanced_records, list):
        for rec in advanced_records:
            if not isinstance(rec, dict):
                continue
            status = str(rec.get("change_status") or "").strip().upper()
            if status in {"UNCHANGED", "SAME_VALUE", "METADATA_IGNORED", ""}:
                continue
            text = str(rec.get("revised_evidence") or rec.get("revised_text") or rec.get("original_text") or "")
            if any(kw in text.lower() for kw in CONTRACT_KEYWORDS):
                current = domain_scores.get("CONTRACT_COMPLIANCE", 0.0)
                cap = 20.0
                if current < cap:
                    contrib = round(min(14.0 * p3.STATUS_MULTIPLIERS.get(status, 0.8), cap - current), 2)
                    if contrib > 0:
                        domain_scores["CONTRACT_COMPLIANCE"] = round(current + contrib, 2)
                        factors.append(
                            {
                                "factor_id": _make_id("RISK", [base_risk["tender_id"], "CONTRACT_COMPLIANCE", text[:80]]),
                                "domain": "CONTRACT_COMPLIANCE",
                                "category": "Contract Compliance Risk",
                                "change_status": status,
                                "severity": p3._severity_from_contribution(contrib),
                                "score_contribution": contrib,
                                "what_detected": f"Contract Compliance ({status.replace('_', ' ').title()})",
                                "why_detected": "Detected modified or added contract/legal obligation clause.",
                                "supporting_evidence": {
                                    "original_text": str(rec.get("original_text") or ""),
                                    "revised_text": str(rec.get("revised_text") or ""),
                                    "original_page": rec.get("original_page"),
                                    "revised_page": rec.get("revised_page"),
                                },
                                "source_clause": text[:400],
                                "next_action": "Have legal/procurement review the revised contract obligation.",
                                "verified_fact": False,
                                "requires_human_verification": True,
                            }
                        )

    overall_score = round(min(100.0, sum(domain_scores.values())), 2)
    risk_category = p3.categorize_risk_score(overall_score)

    historical_comparison: dict[str, Any] = {
        "available": False,
        "reason": "Insufficient historical records for baseline comparison.",
    }
    if isinstance(historical_records, list) and len(historical_records) >= 3:
        hist_scores = []
        for rec in historical_records:
            if not isinstance(rec, dict):
                continue
            d = rec.get("change_direction", {})
            norm = {
                "tender_id": rec.get("tender_id", "HIST"),
                "change_direction": [d] if isinstance(d, dict) else [],
                "advanced_comparison": {"records": []},
            }
            hist_scores.append(p3.assess_tender_risk(norm)["overall_risk_score"])
        if hist_scores:
            avg_hist = round(sum(hist_scores) / len(hist_scores), 2)
            historical_comparison = {
                "available": True,
                "historical_sample_count": len(hist_scores),
                "historical_mean_score": avg_hist,
                "delta_from_historical_mean": round(overall_score - avg_hist, 2),
                "note": "Descriptive comparison against available historical dataset; not a market benchmark.",
            }

    return {
        **base_risk,
        "overall_risk_score": overall_score,
        "risk_category": risk_category,
        "risk_factors": factors,
        "total_risk_factors": len(factors),
        "domain_scores": domain_scores,
        "historical_comparison": historical_comparison,
        "prediction_metadata": {
            **base_risk["prediction_metadata"],
            "model_version": PHASE5_MODEL_VERSION,
            "schema_version": DATASET_SCHEMA_VERSION,
        },
    }


# ============================================================
# 2. HISTORICAL TENDER INTELLIGENCE
# ============================================================

def analyze_historical_tender_patterns(records: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Analyze actual historical tender records without inventing outcomes."""
    if not isinstance(records, list) or not records:
        return {
            "status": "INSUFFICIENT_DATA",
            "tenders_analyzed": 0,
            "frequently_modified_fields": {},
            "deadline_direction_counts": {},
            "common_original_fields": {},
            "deadline_shift_hours_stats": None,
            "additional_review_count": 0,
            "disqualification_reasons_documented": [],
            "fact_vs_prediction": "HISTORICAL_FACT_SUMMARY",
            "limitations": ["No historical tender records were supplied."],
        }

    modified_fields: Counter[str] = Counter()
    direction_counts: Counter[str] = Counter()
    original_fields: Counter[str] = Counter()
    shift_hours: list[float] = []
    additional_review_count = 0

    for rec in records:
        if not isinstance(rec, dict):
            continue
        cd = rec.get("change_detection") or {}
        if isinstance(cd, dict) and cd.get("field"):
            modified_fields[str(cd["field"])] += 1

        direction = rec.get("change_direction") or {}
        if isinstance(direction, dict):
            if direction.get("direction"):
                direction_counts[str(direction["direction"]).upper()] += 1
            hours = direction.get("difference_hours")
            if isinstance(hours, (int, float)) and not isinstance(hours, bool):
                shift_hours.append(float(hours))

        sem = rec.get("semantic_matching") or {}
        if isinstance(sem, dict):
            for field in sem.get("original_fields", []) or []:
                original_fields[str(field)] += 1

        ver = rec.get("verification") or {}
        if isinstance(ver, dict) and ver.get("additional_date_review_required"):
            additional_review_count += 1

    shift_stats = None
    if shift_hours:
        shift_stats = {
            "count": len(shift_hours),
            "min_hours": round(min(shift_hours), 2),
            "max_hours": round(max(shift_hours), 2),
            "mean_hours": round(float(np.mean(shift_hours)), 2),
            "median_hours": round(float(np.median(shift_hours)), 2),
        }

    return {
        "status": "LIMITED_HISTORY" if len(records) < p3.MIN_ML_TRAINING_SAMPLES else "SUFFICIENT_HISTORY",
        "tenders_analyzed": len(records),
        "frequently_modified_fields": dict(modified_fields.most_common()),
        "deadline_direction_counts": dict(direction_counts),
        "common_original_fields": dict(original_fields.most_common()),
        "deadline_shift_hours_stats": shift_stats,
        "additional_review_count": additional_review_count,
        "disqualification_reasons_documented": [],
        "fact_vs_prediction": "HISTORICAL_FACT_SUMMARY",
        "limitations": [
            f"Summary reflects only {len(records)} actual historical record(s).",
            "Observed distributions are descriptive statistics, not generalizable probabilities.",
            "No documented supplier disqualification outcomes exist in the dataset.",
        ],
    }


# ============================================================
# 3. SUPPLIER ELIGIBILITY PREDICTION
# ============================================================

def predict_supplier_eligibility(
    tender_report: dict[str, Any],
    *,
    supplier_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assess supplier eligibility conservatively using only supplied evidence."""
    risk = p3.assess_tender_risk(tender_report)
    factors = risk.get("risk_factors", [])

    passed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    missing: list[str] = []
    manual_checks: list[str] = []
    supporting_clauses: list[str] = []

    if not isinstance(supplier_profile, dict) or not supplier_profile:
        missing.append("No supplier profile provided for qualification verification.")
        for f in factors:
            if f["domain"] in {"ELIGIBILITY", "TURNOVER", "EMD", "DOCUMENT_REQUIREMENT", "TECHNICAL_SPEC"}:
                supporting_clauses.append(f["source_clause"])
                manual_checks.append(f"Verify supplier compliance for: {f['category']}")
        return {
            "eligibility_status": "INSUFFICIENT_INFORMATION",
            "passed_requirements": passed,
            "failed_requirements": failed,
            "missing_information": missing,
            "manual_verification_required": manual_checks,
            "supporting_clauses": supporting_clauses[:10],
            "verified_fact": False,
        }

    financials = supplier_profile.get("financial") or {}
    experience = supplier_profile.get("experience") or {}
    certs = supplier_profile.get("certifications") or []
    evidence = supplier_profile.get("evidence") or {}

    if isinstance(evidence, dict) and evidence.get("rejected_documents"):
        failed.append(
            {
                "requirement": "Supporting Evidence Integrity",
                "reason": f"{len(evidence['rejected_documents'])} evidence document(s) were rejected.",
            }
        )

    for f in factors:
        domain = f["domain"]
        clause = f["source_clause"]
        if domain not in {"ELIGIBILITY", "TURNOVER", "EMD", "DOCUMENT_REQUIREMENT", "TECHNICAL_SPEC"}:
            continue
        supporting_clauses.append(clause)

        if domain == "TURNOVER":
            req_amt = _parse_amount_inr(clause)
            sup_amt = financials.get("annual_turnover_inr")
            if req_amt is not None and isinstance(sup_amt, (int, float)):
                if sup_amt >= req_amt:
                    passed.append({"requirement": "Minimum Turnover", "detail": f"Supplier {sup_amt:,.0f} >= Required {req_amt:,.0f} INR"})
                else:
                    failed.append({"requirement": "Minimum Turnover", "reason": f"Supplier {sup_amt:,.0f} < Required {req_amt:,.0f} INR"})
            else:
                missing.append("Annual turnover value missing in supplier profile or tender clause.")
                manual_checks.append("Manually verify audited turnover threshold against official clause.")

        elif domain == "EMD":
            req_emd = _parse_amount_inr(clause)
            sup_emd = financials.get("available_emd_inr")
            if req_emd is not None and isinstance(sup_emd, (int, float)):
                if sup_emd >= req_emd:
                    passed.append({"requirement": "EMD Capacity", "detail": f"Available {sup_emd:,.0f} >= Required {req_emd:,.0f} INR"})
                else:
                    failed.append({"requirement": "EMD Capacity", "reason": f"Available {sup_emd:,.0f} < Required {req_emd:,.0f} INR"})
            else:
                missing.append("EMD liquidity/amount could not be verified automatically.")
                manual_checks.append("Manually confirm required EMD amount and instrument.")

        elif domain == "ELIGIBILITY":
            if "iso" in clause.lower() and isinstance(certs, list) and certs:
                if any("iso" in str(c).lower() for c in certs):
                    passed.append({"requirement": "ISO Certification", "detail": "Matching ISO certification found in profile (unverified)."})
                else:
                    failed.append({"requirement": "ISO Certification", "reason": "No ISO certification recorded in supplier profile."})
            elif experience.get("years_experience") is None:
                missing.append("Supplier experience/qualification records are missing.")
                manual_checks.append("Manually verify eligibility criteria against credentials.")
            else:
                manual_checks.append("Manually confirm tender-specific eligibility condition.")

        elif domain == "DOCUMENT_REQUIREMENT":
            if isinstance(evidence, dict) and evidence.get("verified_documents"):
                passed.append({"requirement": "Verified Documents Present", "detail": f"{len(evidence['verified_documents'])} verified document(s) on file."})
            else:
                missing.append("No verified supporting documents recorded for documentation requirement.")
                manual_checks.append("Upload and verify mandatory tender certificates.")

        elif domain == "TECHNICAL_SPEC":
            manual_checks.append("Technical compliance requires engineering review against datasheets.")

    if failed:
        status = "NOT_ELIGIBLE"
    elif missing and not passed:
        status = "INSUFFICIENT_INFORMATION"
    elif manual_checks:
        status = "MANUAL_REVIEW_REQUIRED" if missing else "POTENTIALLY_ELIGIBLE"
    elif passed:
        status = "ELIGIBLE"
    else:
        status = "INSUFFICIENT_INFORMATION"

    return {
        "eligibility_status": status,
        "passed_requirements": passed,
        "failed_requirements": failed,
        "missing_information": sorted(set(missing)),
        "manual_verification_required": sorted(set(manual_checks)),
        "supporting_clauses": supporting_clauses[:10],
        "verified_fact": False,
    }


# ============================================================
# 4. FINANCIAL RISK INTELLIGENCE
# ============================================================

def analyze_financial_risks(
    risk_assessment: dict[str, Any],
    *,
    supplier_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Identify EMD, turnover, and financial threshold risks without inventing values."""
    fin_factors = [
        f for f in risk_assessment.get("risk_factors", [])
        if f["domain"] in {"EMD", "TURNOVER"}
    ]
    findings: list[dict[str, Any]] = []
    supplier_financials = (supplier_profile or {}).get("financial") if isinstance(supplier_profile, dict) else {}

    for f in fin_factors:
        orig_amt = _parse_amount_inr(f["supporting_evidence"].get("original_text", ""))
        rev_amt = _parse_amount_inr(f["supporting_evidence"].get("revised_text", ""))
        delta_pct = None
        if orig_amt and rev_amt is not None and orig_amt > 0:
            delta_pct = round(((rev_amt - orig_amt) / orig_amt) * 100.0, 2)

        gap_note = "Supplier financial profile not provided; gap cannot be computed."
        if f["domain"] == "TURNOVER" and rev_amt is not None and isinstance(supplier_financials.get("annual_turnover_inr"), (int, float)):
            diff = supplier_financials["annual_turnover_inr"] - rev_amt
            gap_note = "Surplus of INR " + f"{diff:,.0f}" if diff >= 0 else "Shortfall of INR " + f"{abs(diff):,.0f}"
        elif f["domain"] == "EMD" and rev_amt is not None and isinstance(supplier_financials.get("available_emd_inr"), (int, float)):
            diff = supplier_financials["available_emd_inr"] - rev_amt
            gap_note = "EMD surplus of INR " + f"{diff:,.0f}" if diff >= 0 else "EMD shortfall of INR " + f"{abs(diff):,.0f}"

        findings.append(
            {
                "factor_id": f["factor_id"],
                "domain": f["domain"],
                "original_amount_inr": orig_amt,
                "revised_amount_inr": rev_amt,
                "change_percent": delta_pct,
                "supplier_gap_assessment": gap_note,
                "reason": f["why_detected"],
                "source_clause": f["source_clause"],
            }
        )

    risk_level = (
        "HIGH"
        if any((x["change_percent"] or 0) >= 25 or "Shortfall" in x["supplier_gap_assessment"] or "shortfall" in x["supplier_gap_assessment"] for x in findings)
        else ("MEDIUM" if findings else "LOW")
    )

    return {
        "financial_risk_level": risk_level,
        "findings": findings,
        "total_financial_factors": len(findings),
        "verified_fact": False,
    }


# ============================================================
# 5. DEADLINE PREDICTION INTELLIGENCE
# ============================================================

def analyze_deadline_intelligence(
    tender_report: dict[str, Any],
    *,
    historical_records: list[dict[str, Any]] | None = None,
    reference_time_utc: datetime | None = None,
) -> dict[str, Any]:
    """Separate observed deadline changes from baseline pressure indicators."""
    now = reference_time_utc or _utc_now()
    observed: list[dict[str, Any]] = []
    min_remaining_hours: float | None = None

    for rec in tender_report.get("change_direction", []) or []:
        if not isinstance(rec, dict):
            continue
        direction = str(rec.get("direction") or "UNKNOWN").upper()
        rev_val = str(rec.get("revised_value") or "")
        rev_dt = _parse_date_utc(rev_val)
        remaining_hours = round((rev_dt - now).total_seconds() / 3600.0, 2) if rev_dt else None
        if remaining_hours is not None:
            min_remaining_hours = remaining_hours if min_remaining_hours is None else min(min_remaining_hours, remaining_hours)

        observed.append(
            {
                "field": rec.get("field", "PRE_BID_DATE"),
                "direction": direction,
                "original_value": rec.get("original_value"),
                "revised_value": rev_val,
                "difference_hours": rec.get("difference_hours"),
                "remaining_preparation_hours": remaining_hours,
                "classification": "OBSERVED_CHANGE",
            }
        )

    pressure = "LOW"
    if any(o["direction"] == "ADVANCED" for o in observed) or (min_remaining_hours is not None and 0 <= min_remaining_hours <= 72):
        pressure = "HIGH"
    elif observed:
        pressure = "MEDIUM"

    hist_summary = analyze_historical_tender_patterns(historical_records)
    return {
        "observed_deadline_changes": observed,
        "compliance_pressure_indicator": pressure,
        "min_remaining_preparation_hours": min_remaining_hours,
        "statistical_baseline_available": hist_summary["tenders_analyzed"] >= p3.MIN_ML_TRAINING_SAMPLES,
        "historical_direction_counts": hist_summary["deadline_direction_counts"],
        "official_deadline_notice": (
            "Indicators and historical summaries are NOT official tender deadlines. "
            "Always confirm dates in the official portal and corrigendum PDF."
        ),
    }


# ============================================================
# 6. ML READINESS, TRAINING GUARD & EVALUATION FRAMEWORK
# ============================================================

def evaluate_ml_readiness_and_models(
    samples: list[dict[str, Any]] | None,
    *,
    feature_keys: list[str] | None = None,
    label_key: str = "label",
    id_key: str = "tender_id",
    dataset_version: str = "unknown",
    random_state: int = 42,
) -> dict[str, Any]:
    """Validate ML readiness (size, class balance, leakage) before training sklearn models."""
    sufficiency = p3.check_data_sufficiency(samples, label_key=label_key)
    if not sufficiency["sufficient_for_ml"] or not isinstance(samples, list):
        return {
            "ml_training_enabled": False,
            "recommended_mode": "RULE_BASED_STATISTICAL_BASELINE",
            "reason": sufficiency["reason"],
            "data_sufficiency": sufficiency,
            "models_evaluated": [],
            "dataset_version": dataset_version,
            "model_version": PHASE5_MODEL_VERSION,
            "evaluation_date_utc": _utc_now_iso(),
        }

    # Check class balance & duplicate IDs (leakage guard).
    labels = [s.get(label_key) for s in samples if isinstance(s, dict) and s.get(label_key) is not None]
    class_counts = Counter(labels)
    min_class_count = min(class_counts.values()) if class_counts else 0
    if min_class_count < MIN_CLASS_SAMPLES:
        return {
            "ml_training_enabled": False,
            "recommended_mode": "RULE_BASED_STATISTICAL_BASELINE",
            "reason": f"Class imbalance: smallest class has {min_class_count} sample(s); need >= {MIN_CLASS_SAMPLES}.",
            "class_distribution": dict(class_counts),
            "models_evaluated": [],
            "dataset_version": dataset_version,
            "model_version": PHASE5_MODEL_VERSION,
            "evaluation_date_utc": _utc_now_iso(),
        }

    ids = [str(s.get(id_key)) for s in samples if isinstance(s, dict) and s.get(id_key) is not None]
    if len(ids) != len(set(ids)):
        return {
            "ml_training_enabled": False,
            "recommended_mode": "RULE_BASED_STATISTICAL_BASELINE",
            "reason": "Duplicate record IDs detected; split rejected to prevent train/test data leakage.",
            "models_evaluated": [],
            "dataset_version": dataset_version,
            "model_version": PHASE5_MODEL_VERSION,
            "evaluation_date_utc": _utc_now_iso(),
        }

    keys = feature_keys or [
        k for k in samples[0].keys()
        if k not in {label_key, id_key} and isinstance(samples[0].get(k), (int, float))
    ]
    if not keys:
        return {
            "ml_training_enabled": False,
            "recommended_mode": "RULE_BASED_STATISTICAL_BASELINE",
            "reason": "No numeric feature columns available for ML training.",
            "models_evaluated": [],
            "dataset_version": dataset_version,
            "model_version": PHASE5_MODEL_VERSION,
            "evaluation_date_utc": _utc_now_iso(),
        }

    X = np.array([[float(s.get(k, 0.0)) for k in keys] for s in samples], dtype=np.float64)
    y = np.array(labels)
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.25, stratify=y, random_state=random_state
    )

    candidates = {
        "LogisticRegression": Pipeline([("scaler", StandardScaler()), ("clf", LogisticRegression(max_iter=500, random_state=random_state))]),
        "DecisionTree": DecisionTreeClassifier(max_depth=4, random_state=random_state),
        "RandomForest": RandomForestClassifier(n_estimators=50, max_depth=5, random_state=random_state),
        "GradientBoosting": GradientBoostingClassifier(n_estimators=50, random_state=random_state),
    }

    cv_splits = min(5, max(2, min(Counter(y_train).values())))
    cv = StratifiedKFold(n_splits=cv_splits, shuffle=True, random_state=random_state)

    results: list[dict[str, Any]] = []
    for name, model in candidates.items():
        cv_scores = cross_val_score(model, X_train, y_train, cv=cv, scoring="f1_macro")
        model.fit(X_train, y_train)
        y_pred = model.predict(X_test)
        y_prob = model.predict_proba(X_test)[:, 1] if (hasattr(model, "predict_proba") and len(set(y)) == 2) else None
        metrics = evaluate_prediction_reliability(
            y_test.tolist(),
            y_pred.tolist(),
            y_prob=y_prob.tolist() if y_prob is not None else None,
            dataset_version=dataset_version,
            model_version=f"{name}-{PHASE5_MODEL_VERSION}",
            train_sample_count=len(X_train),
        )
        metrics["model_name"] = name
        metrics["cv_f1_macro_mean"] = round(float(np.mean(cv_scores)), 4)
        results.append(metrics)

    return {
        "ml_training_enabled": True,
        "recommended_mode": "SUPERVISED_ML_EVALUATED",
        "class_distribution": dict(class_counts),
        "train_sample_count": len(X_train),
        "test_sample_count": len(X_test),
        "feature_keys": keys,
        "models_evaluated": sorted(results, key=lambda r: r["f1_macro"], reverse=True),
        "dataset_version": dataset_version,
        "model_version": PHASE5_MODEL_VERSION,
        "evaluation_date_utc": _utc_now_iso(),
    }


def evaluate_prediction_reliability(
    y_true: list[Any],
    y_pred: list[Any],
    *,
    y_prob: list[float] | None = None,
    dataset_version: str = "unknown",
    model_version: str = PHASE5_MODEL_VERSION,
    train_sample_count: int = 0,
) -> dict[str, Any]:
    """Compute rigorous reliability metrics including FPR, FNR, and binary ROC-AUC."""
    if not isinstance(y_true, list) or not isinstance(y_pred, list) or not y_true or len(y_true) != len(y_pred):
        return {
            "evaluated": False,
            "reason": "Equal-length non-empty y_true and y_pred lists are required.",
        }

    unique_labels = sorted(set(y_true) | set(y_pred))
    cm = confusion_matrix(y_true, y_pred, labels=unique_labels)

    fpr: float | None = None
    fnr: float | None = None
    roc_auc: float | None = None
    if len(unique_labels) == 2 and cm.shape == (2, 2):
        tn, fp, fn, tp = cm.ravel()
        fpr = round(float(fp / (fp + tn)), 4) if (fp + tn) > 0 else 0.0
        fnr = round(float(fn / (fn + tp)), 4) if (fn + tp) > 0 else 0.0
        if y_prob is not None and len(y_prob) == len(y_true) and len(set(y_true)) == 2:
            try:
                y_bin = [1 if val == unique_labels[1] else 0 for val in y_true]
                roc_auc = round(float(roc_auc_score(y_bin, y_prob)), 4)
            except ValueError:
                roc_auc = None

    return {
        "evaluated": True,
        "dataset_version": dataset_version,
        "model_version": model_version,
        "evaluation_date_utc": _utc_now_iso(),
        "train_sample_count": train_sample_count,
        "test_sample_count": len(y_true),
        "labels": [str(x) for x in unique_labels],
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "precision_macro": round(float(precision_score(y_true, y_pred, labels=unique_labels, average="macro", zero_division=0)), 4),
        "recall_macro": round(float(recall_score(y_true, y_pred, labels=unique_labels, average="macro", zero_division=0)), 4),
        "f1_macro": round(float(f1_score(y_true, y_pred, labels=unique_labels, average="macro", zero_division=0)), 4),
        "false_positive_rate": fpr,
        "false_negative_rate": fnr,
        "roc_auc": roc_auc,
        "confusion_matrix": cm.tolist(),
        "limitations": [
            "Metrics reflect only the supplied independent test set.",
            "No calibration claim is made without sufficient out-of-sample data.",
        ],
    }


# ============================================================
# 7. ADVANCED EXPLAINABLE AI & RISK ALERTS
# ============================================================

def build_advanced_xai(
    base_xai: dict[str, Any],
    eligibility: dict[str, Any],
    financial: dict[str, Any],
    deadline: dict[str, Any],
) -> dict[str, Any]:
    """Extend Phase-3 XAI with missing evidence and counterfactual notes."""
    missing_evidence = list(eligibility.get("missing_information", []))
    if not financial.get("findings"):
        missing_evidence.append("No explicit financial threshold delta detected for automated gap check.")

    what_could_change: list[str] = []
    if missing_evidence:
        what_could_change.append("Providing verified supplier financial, experience, and certificate records.")
    if deadline.get("observed_deadline_changes"):
        what_could_change.append("A subsequent official corrigendum modifying the submission or pre-bid deadline.")

    return {
        **base_xai,
        "what_predicted": {
            "risk_category": base_xai.get("risk_category"),
            "risk_score": base_xai.get("overall_risk_score"),
            "eligibility_status": eligibility.get("eligibility_status"),
            "financial_risk_level": financial.get("financial_risk_level"),
            "deadline_pressure": deadline.get("compliance_pressure_indicator"),
        },
        "why_predicted": (
            f"Derived from {len(base_xai.get('factor_explanations', []))} evidence-backed "
            "clause/deadline change factor(s) and supplied supplier qualification data."
        ),
        "influencing_features": base_xai.get("score_contributions", {}),
        "missing_evidence": missing_evidence,
        "what_could_change_prediction": what_could_change,
    }


def generate_risk_alerts(
    tender_id: str,
    risk_assessment: dict[str, Any],
    eligibility: dict[str, Any],
    financial: dict[str, Any],
    deadline: dict[str, Any],
) -> list[dict[str, Any]]:
    """Generate deduplicated, evidence-backed risk alerts."""
    alerts: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _add(severity: str, category: str, evidence: str, action: str) -> None:
        key = f"{severity}|{category}|{evidence[:80]}"
        if key in seen_keys:
            return
        seen_keys.add(key)
        alerts.append(
            {
                "alert_id": _make_id("ALT", [tender_id, key]),
                "severity": severity,
                "tender_id": tender_id,
                "risk_category": category,
                "supporting_evidence": evidence,
                "recommended_action": action,
            }
        )

    for f in risk_assessment.get("risk_factors", []):
        if f["severity"] in {"CRITICAL", "HIGH"}:
            _add(f["severity"], f["category"], f["source_clause"], f["next_action"])

    if eligibility.get("eligibility_status") == "NOT_ELIGIBLE":
        for fail in eligibility.get("failed_requirements", []):
            _add("CRITICAL", "Eligibility Failure", fail.get("reason", ""), "Review qualification gap or partner/JV option.")

    for fin in financial.get("findings", []):
        if "shortfall" in fin["supplier_gap_assessment"].lower():
            _add("HIGH", "Financial Qualification Gap", fin["supplier_gap_assessment"], "Verify funding/EMD capacity before bidding.")

    if deadline.get("compliance_pressure_indicator") == "HIGH":
        rem = deadline.get("min_remaining_preparation_hours")
        ev = f"Approaching/advanced deadline (remaining hours: {rem})" if rem is not None else "Deadline moved earlier."
        _add("HIGH", "Deadline Pressure", ev, "Prioritize bid submission checklist immediately.")

    return alerts


# ============================================================
# 8. ORCHESTRATION, WORKSPACE ISOLATION & RBAC
# ============================================================

def run_phase5_intelligence(
    tender_report: dict[str, Any],
    *,
    supplier_profile: dict[str, Any] | None = None,
    historical_records: list[dict[str, Any]] | None = None,
    reference_time_utc: datetime | None = None,
) -> dict[str, Any]:
    """Execute Phase-5 predictive intelligence extending Phase-3."""
    risk = assess_advanced_tender_risk(tender_report, historical_records=historical_records)
    insights = p3.generate_predictive_insights(tender_report, risk, historical_records=historical_records)
    supplier_impact = p3.analyze_supplier_impact_intelligence(tender_report, risk, supplier_profile=supplier_profile)
    recommendations = p3.generate_intelligent_recommendations(risk, supplier_impact=supplier_impact)
    base_xai = p3.build_xai_explanations(risk, insights, recommendations)

    historical = analyze_historical_tender_patterns(historical_records)
    eligibility = predict_supplier_eligibility(tender_report, supplier_profile=supplier_profile)
    financial = analyze_financial_risks(risk, supplier_profile=supplier_profile)
    deadline = analyze_deadline_intelligence(
        tender_report,
        historical_records=historical_records,
        reference_time_utc=reference_time_utc,
    )
    ml_status = evaluate_ml_readiness_and_models(
        historical_records,
        dataset_version="historical-v1",
    )
    advanced_xai = build_advanced_xai(base_xai, eligibility, financial, deadline)
    alerts = generate_risk_alerts(risk["tender_id"], risk, eligibility, financial, deadline)

    return {
        "tender_id": risk["tender_id"],
        "risk_assessment": risk,
        "predictive_insights": insights,
        "supplier_impact": supplier_impact,
        "eligibility_prediction": eligibility,
        "financial_intelligence": financial,
        "deadline_intelligence": deadline,
        "historical_analysis": historical,
        "ml_readiness": ml_status,
        "recommendations": recommendations,
        "xai": advanced_xai,
        "alerts": alerts,
        "prediction_metadata": risk["prediction_metadata"],
    }


def load_user_phase5_intelligence(
    user_id: Any,
    *,
    actor_user_id: Any = None,
    supplier_profile: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Load Phase-5 intelligence strictly for the owning user's isolated workspace."""
    if actor_user_id is not None:
        auth.require_resource_ownership(
            actor_user_id,
            user_id,
            allow_admin=False,
            resource="phase5_predictive_intelligence",
        )
        auth.require_permission(actor_user_id, "ai_intelligence_reports")

    ws = user_workspace.get_user_workspace(user_id)
    report_path = ws["analysis_dir"] / "uploaded_tender_report.json"
    if user_workspace.is_link_or_junction(report_path) or not report_path.exists():
        return None
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict):
        return None
    return run_phase5_intelligence(data, supplier_profile=supplier_profile)


def load_admin_demo_phase5_intelligence(
    actor_user_id: Any,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """Load Phase-5 intelligence for shared demonstration tenders (admin-only)."""
    auth.require_permission(actor_user_id, "supplier_digital_twin")
    root = user_workspace.BASE_DIR if base_dir is None else Path(base_dir)
    report_file = root / "data" / "processed" / "changes" / "ai_intelligence_report.json"
    if not report_file.exists():
        return {"tenders": [], "historical_analysis": analyze_historical_tender_patterns([]), "ml_readiness": evaluate_ml_readiness_and_models([])}

    try:
        records = json.loads(report_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"tenders": [], "historical_analysis": analyze_historical_tender_patterns([]), "ml_readiness": evaluate_ml_readiness_and_models([])}

    if not isinstance(records, list):
        records = []

    bundles = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        direction = rec.get("change_direction", {})
        norm = {
            "tender_id": rec.get("tender_id", "UNKNOWN"),
            "change_direction": [direction] if isinstance(direction, dict) else [],
            "advanced_comparison": {"records": []},
        }
        bundles.append(run_phase5_intelligence(norm, historical_records=records))

    return {
        "tenders": bundles,
        "historical_analysis": analyze_historical_tender_patterns(records),
        "ml_readiness": evaluate_ml_readiness_and_models(records, dataset_version="demo-5-tenders"),
    }
