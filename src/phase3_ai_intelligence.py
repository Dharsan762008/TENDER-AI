from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from src import authentication as auth
from src import user_workspace


MODEL_VERSION = "3.0.0-baseline"
PREDICTION_SCHEMA_VERSION = "3.0"
MIN_ML_TRAINING_SAMPLES = 30
MIN_ML_CLASSES = 2

RISK_CATEGORY_THRESHOLDS = (
    (75, "Critical"),
    (50, "High"),
    (25, "Medium"),
    (0, "Low"),
)

# Transparent keyword rules mapped to risk domains and maximum category caps.
DOMAIN_RULES: dict[str, dict[str, Any]] = {
    "BID_DEADLINE": {
        "label": "Bid Submission Deadline",
        "keywords": (
            "bid submission",
            "submission deadline",
            "closing date",
            "last date",
            "due date",
            "opening date",
            "extended",
        ),
        "base_weight": 22,
        "max_score": 28,
        "recommendation_title": "Reassess bid submission readiness",
        "next_action": (
            "Verify the revised official submission deadline and update "
            "the internal bid submission schedule immediately."
        ),
    },
    "PRE_BID_DEADLINE": {
        "label": "Pre-Bid Meeting Change",
        "keywords": ("pre-bid", "pre bid", "pre_bid", "prebid", "clarification meeting"),
        "base_weight": 15,
        "max_score": 20,
        "recommendation_title": "Reassess pre-bid meeting readiness",
        "next_action": (
            "Confirm the revised pre-bid meeting date/time and submit "
            "clarification questions before the cutoff."
        ),
    },
    "EMD": {
        "label": "EMD Requirement Change",
        "keywords": ("emd", "earnest money", "bid security", "bank guarantee"),
        "base_weight": 20,
        "max_score": 24,
        "recommendation_title": "Verify changed EMD requirements",
        "next_action": (
            "Recalculate the required Earnest Money Deposit (EMD) amount, "
            "validity period, and acceptable payment instrument."
        ),
    },
    "ELIGIBILITY": {
        "label": "Eligibility Requirement Change",
        "keywords": (
            "eligibility",
            "eligible",
            "qualification",
            "experience",
            "past performance",
            "blacklisted",
            "debarred",
            "disqualif",
            "iso",
        ),
        "base_weight": 22,
        "max_score": 26,
        "recommendation_title": "Review revised eligibility conditions",
        "next_action": (
            "Audit bidder qualification criteria against verified company "
            "credentials and past project certificates."
        ),
    },
    "TURNOVER": {
        "label": "Turnover & Financial Qualification",
        "keywords": (
            "turnover",
            "annual turnover",
            "net worth",
            "financial capacity",
            "solvency",
            "tender fee",
        ),
        "base_weight": 20,
        "max_score": 24,
        "recommendation_title": "Recalculate financial qualification",
        "next_action": (
            "Recompute audited turnover, net worth, and liquidity thresholds "
            "using certified financial statements."
        ),
    },
    "TECHNICAL_SPEC": {
        "label": "Technical Specification Change",
        "keywords": (
            "technical",
            "specification",
            "hardware",
            "software",
            "compliance",
            "performance",
            "architecture",
            "warranty",
            "sla",
        ),
        "base_weight": 18,
        "max_score": 22,
        "recommendation_title": "Review technical specification changes",
        "next_action": (
            "Cross-check revised technical parameters and SLA targets "
            "against the proposed solution and vendor datasheets."
        ),
    },
    "DOCUMENT_REQUIREMENT": {
        "label": "Document Requirement Change",
        "keywords": (
            "document",
            "certificate",
            "declaration",
            "affidavit",
            "annexure",
            "attachment",
            "upload",
            "proof",
            "gst",
            "pan",
            "msme",
        ),
        "base_weight": 14,
        "max_score": 18,
        "recommendation_title": "Prepare missing or revised documents",
        "next_action": (
            "Update the bid document checklist and prepare signed, valid "
            "supporting certificates and annexures."
        ),
    },
    "MISSING_OR_AMBIGUOUS": {
        "label": "Missing or Ambiguous Requirement",
        "keywords": (),
        "base_weight": 12,
        "max_score": 20,
        "recommendation_title": "Verify ambiguous or missing requirements",
        "next_action": (
            "Manually compare the original tender and official corrigendum "
            "to confirm whether this requirement remains applicable."
        ),
    },
}

STATUS_MULTIPLIERS: dict[str, float] = {
    "REMOVED": 1.15,
    "ADVANCED": 1.2,
    "ADDED": 1.0,
    "MODIFIED": 1.0,
    "DIFFERENT": 1.0,
    "POSTPONED": 0.65,
    "NOT_MENTIONED_IN_CORRIGENDUM": 0.75,
    "NOT_FOUND_IN_CORRIGENDUM_TEXT": 0.75,
    "REQUIRES_MANUAL_REVIEW": 0.85,
    "MANUAL_REVIEW": 0.85,
    "REVIEW_REQUIRED": 0.85,
    "UNCHANGED": 0.0,
    "SAME_VALUE": 0.0,
    "METADATA_IGNORED": 0.0,
}

AMBIGUOUS_STATUSES = frozenset(
    {
        "NOT_MENTIONED_IN_CORRIGENDUM",
        "NOT_FOUND_IN_CORRIGENDUM_TEXT",
        "REQUIRES_MANUAL_REVIEW",
        "MANUAL_REVIEW",
        "REVIEW_REQUIRED",
    }
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _make_id(prefix: str, payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10].upper()
    return f"{prefix}-{digest}"


def categorize_risk_score(score: float | int) -> str:
    """Categorize a 0-100 numeric risk score into Low, Medium, High, or Critical."""
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        raise ValueError("Risk score must be numeric.")
    bounded = max(0.0, min(100.0, float(score)))
    for threshold, label in RISK_CATEGORY_THRESHOLDS:
        if bounded >= threshold:
            return label
    return "Low"


def _detect_domains(text: str, field_name: str = "") -> list[str]:
    combined = f"{field_name} {text}".lower()
    matched: list[str] = []
    for domain, rule in DOMAIN_RULES.items():
        keywords = rule["keywords"]
        if not keywords:
            continue
        if any(keyword in combined for keyword in keywords):
            matched.append(domain)
    return matched


def _severity_from_contribution(points: float) -> str:
    if points >= 20:
        return "CRITICAL"
    if points >= 14:
        return "HIGH"
    if points >= 8:
        return "MEDIUM"
    return "LOW"


def _extract_clause_candidates(tender_report: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize uploaded-pair reports and unified/legacy reports into change items."""
    candidates: list[dict[str, Any]] = []

    # 1. Uploaded tender report format: advanced_comparison.records
    advanced = tender_report.get("advanced_comparison")
    if isinstance(advanced, dict):
        records = advanced.get("records", [])
        if isinstance(records, list):
            for rec in records:
                if not isinstance(rec, dict):
                    continue
                status = str(rec.get("change_status") or "").strip().upper()
                if status in {"UNCHANGED", "SAME_VALUE", "METADATA_IGNORED", ""}:
                    continue
                candidates.append(
                    {
                        "source": "advanced_comparison",
                        "field": str(rec.get("change_category") or ""),
                        "status": status,
                        "original_text": str(
                            rec.get("original_evidence") or rec.get("original_text") or ""
                        ).strip(),
                        "revised_text": str(
                            rec.get("revised_evidence") or rec.get("revised_text") or ""
                        ).strip(),
                        "original_page": rec.get("original_page"),
                        "revised_page": rec.get("revised_page"),
                        "reason": str(rec.get("reason") or "").strip(),
                    }
                )

    # 2. Uploaded tender report format: change_direction list
    directions = tender_report.get("change_direction")
    if isinstance(directions, list):
        for rec in directions:
            if not isinstance(rec, dict):
                continue
            direction = str(rec.get("direction") or rec.get("change_status") or "").strip().upper()
            if direction in {"UNCHANGED", "SAME_VALUE", ""}:
                continue
            orig_val = str(rec.get("original_value") or "").strip()
            rev_val = str(rec.get("revised_value") or "").strip()
            diff_hours = rec.get("difference_hours")
            candidates.append(
                {
                    "source": "change_direction",
                    "field": str(rec.get("field") or "PRE_BID_DATE"),
                    "status": direction,
                    "original_text": orig_val,
                    "revised_text": rev_val,
                    "original_page": rec.get("original_page"),
                    "revised_page": rec.get("revised_page"),
                    "difference_hours": diff_hours,
                    "reason": (
                        f"Date moved {direction.lower()}"
                        + (f" by {abs(diff_hours)} hours." if isinstance(diff_hours, (int, float)) else ".")
                    ),
                }
            )

    # 3. Optional explicit date_changes / risk_register lists (demo/unified schema)
    date_changes = tender_report.get("date_changes")
    if isinstance(date_changes, list):
        for rec in date_changes:
            if not isinstance(rec, dict):
                continue
            status = str(rec.get("status") or "").strip().upper()
            if status in {"NOT_APPLICABLE", "UNCHANGED", "SAME_VALUE", ""}:
                continue
            candidates.append(
                {
                    "source": "date_changes",
                    "field": str(rec.get("event_type") or "DEADLINE"),
                    "status": status,
                    "original_text": str(rec.get("original_date") or "").strip(),
                    "revised_text": str(rec.get("revised_date") or "").strip(),
                    "original_page": rec.get("original_page"),
                    "revised_page": rec.get("revised_page"),
                    "reason": str(rec.get("recommended_action") or "").strip(),
                }
            )

    return candidates


def assess_tender_risk(tender_report: dict[str, Any] | None) -> dict[str, Any]:
    """Compute an explainable 0-100 tender risk assessment from actual report evidence.

    Never fabricates risk factors for empty, unchanged, or unsupported inputs.
    """
    if not isinstance(tender_report, dict):
        raise ValueError("Tender report must be a dictionary.")

    tender_id = str(tender_report.get("tender_id") or "UPLOADED_TENDER")
    candidates = _extract_clause_candidates(tender_report)

    risk_factors: list[dict[str, Any]] = []
    domain_totals: dict[str, float] = {}
    seen_signatures: set[str] = set()

    for item in candidates:
        status = item["status"]
        multiplier = STATUS_MULTIPLIERS.get(status, 0.75)
        if multiplier <= 0:
            continue

        evidence_text = item["revised_text"] or item["original_text"]
        combined_text = f"{item['original_text']} {item['revised_text']} {item['reason']}".strip()
        domains = _detect_domains(combined_text, item["field"])

        if not domains:
            if status in AMBIGUOUS_STATUSES:
                domains = ["MISSING_OR_AMBIGUOUS"]
            else:
                continue

        for domain in domains:
            sig = f"{domain}|{status}|{evidence_text[:120]}|{item['field']}"
            if sig in seen_signatures:
                continue
            seen_signatures.add(sig)

            rule = DOMAIN_RULES[domain]
            current_domain_score = domain_totals.get(domain, 0.0)
            max_domain_score = float(rule["max_score"])
            remaining_cap = max(0.0, max_domain_score - current_domain_score)
            if remaining_cap <= 0:
                continue

            raw_points = round(float(rule["base_weight"]) * multiplier, 2)
            contribution = round(min(raw_points, remaining_cap), 2)
            domain_totals[domain] = round(current_domain_score + contribution, 2)

            if status in AMBIGUOUS_STATUSES:
                why_text = (
                    f"{rule['label']} could not be confirmed in the revised document "
                    f"(status: {status}). Absence from a corrigendum does not prove removal."
                )
            elif status == "ADVANCED":
                why_text = (
                    f"{rule['label']} moved earlier ({item['reason'] or 'reduced preparation time'})."
                )
            elif status == "POSTPONED":
                why_text = (
                    f"{rule['label']} moved later ({item['reason'] or 'schedule extended'})."
                )
            elif status == "REMOVED":
                why_text = (
                    f"Clause related to {rule['label']} appears explicitly removed "
                    "and requires official verification."
                )
            else:
                why_text = (
                    f"Detected {status.lower().replace('_', ' ')} content affecting "
                    f"{rule['label']}."
                )

            factor_id = _make_id(
                "RISK",
                [tender_id, domain, status, item["original_page"], item["revised_page"], evidence_text[:100]],
            )

            risk_factors.append(
                {
                    "factor_id": factor_id,
                    "domain": domain,
                    "category": rule["label"],
                    "change_status": status,
                    "severity": _severity_from_contribution(contribution),
                    "score_contribution": contribution,
                    "what_detected": f"{rule['label']} ({status.replace('_', ' ').title()})",
                    "why_detected": why_text,
                    "supporting_evidence": {
                        "original_text": item["original_text"],
                        "revised_text": item["revised_text"],
                        "original_page": item["original_page"],
                        "revised_page": item["revised_page"],
                    },
                    "source_clause": evidence_text[:400] if evidence_text else "Source clause text not available",
                    "next_action": rule["next_action"],
                    "verified_fact": False,
                    "requires_human_verification": True,
                }
            )

    raw_total = round(sum(domain_totals.values()), 2)
    overall_score = round(min(100.0, max(0.0, raw_total)), 2)
    risk_category = categorize_risk_score(overall_score)

    category_breakdown = {
        DOMAIN_RULES[domain]["label"]: round(val, 2)
        for domain, val in sorted(domain_totals.items(), key=lambda kv: kv[1], reverse=True)
    }

    return {
        "tender_id": tender_id,
        "overall_risk_score": overall_score,
        "raw_score_before_cap": raw_total,
        "risk_category": risk_category,
        "risk_factors": risk_factors,
        "total_risk_factors": len(risk_factors),
        "category_breakdown": category_breakdown,
        "prediction_metadata": {
            "model_version": MODEL_VERSION,
            "schema_version": PREDICTION_SCHEMA_VERSION,
            "engine_mode": "RULE_BASED_EXPLAINABLE_SCORING",
            "generated_at_utc": _utc_now_iso(),
            "fact_vs_prediction": "PRELIMINARY_RISK_ASSESSMENT",
            "human_verification_required": True,
        },
        "limitations": [
            "Risk scores are computed via transparent, capped rule-based weights, not a trained ML classifier.",
            "Absence of a clause from a corrigendum does not confirm deletion.",
            "All findings must be verified against official tender documents.",
        ],
    }


def check_data_sufficiency(
    records: list[Any] | None,
    *,
    label_key: str | None = None,
    min_samples: int = MIN_ML_TRAINING_SAMPLES,
    min_classes: int = MIN_ML_CLASSES,
) -> dict[str, Any]:
    """Assess whether available data justifies supervised ML model training."""
    if not isinstance(records, list):
        return {
            "sufficient_for_ml": False,
            "sample_count": 0,
            "min_samples_required": min_samples,
            "distinct_classes": 0,
            "recommended_mode": "RULE_BASED_STATISTICAL_BASELINE",
            "reason": "No valid historical record list was supplied.",
        }

    count = len(records)
    distinct_classes = 0
    if label_key:
        labels = {
            str(r.get(label_key))
            for r in records
            if isinstance(r, dict) and r.get(label_key) is not None
        }
        distinct_classes = len(labels)

    if count < min_samples:
        return {
            "sufficient_for_ml": False,
            "sample_count": count,
            "min_samples_required": min_samples,
            "distinct_classes": distinct_classes,
            "recommended_mode": "RULE_BASED_STATISTICAL_BASELINE",
            "reason": (
                f"Only {count} record(s) available; at least {min_samples} labeled "
                "records are required before supervised ML training is justified."
            ),
        }

    if label_key and distinct_classes < min_classes:
        return {
            "sufficient_for_ml": False,
            "sample_count": count,
            "min_samples_required": min_samples,
            "distinct_classes": distinct_classes,
            "recommended_mode": "RULE_BASED_STATISTICAL_BASELINE",
            "reason": (
                f"Only {distinct_classes} distinct label class(es) found; at least "
                f"{min_classes} classes are required for supervised classification."
            ),
        }

    return {
        "sufficient_for_ml": True,
        "sample_count": count,
        "min_samples_required": min_samples,
        "distinct_classes": distinct_classes,
        "recommended_mode": "SUPERVISED_ML_ELIGIBLE",
        "reason": "Minimum sample and class thresholds satisfied.",
    }


def generate_predictive_insights(
    tender_report: dict[str, Any],
    risk_assessment: dict[str, Any],
    *,
    historical_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Produce baseline predictive analytics with explicit data-sufficiency status."""
    sufficiency = check_data_sufficiency(historical_records)
    factors = risk_assessment.get("risk_factors", [])
    domains = {f["domain"] for f in factors}
    score = float(risk_assessment.get("overall_risk_score", 0.0))

    deadline_factors = [
        f for f in factors if f["domain"] in {"BID_DEADLINE", "PRE_BID_DEADLINE"}
    ]
    if any(f["change_status"] == "ADVANCED" for f in deadline_factors):
        deadline_sensitivity = {
            "level": "HIGH",
            "basis": "At least one deadline moved earlier, compressing bid preparation time.",
        }
    elif deadline_factors:
        deadline_sensitivity = {
            "level": "MEDIUM",
            "basis": "Schedule modifications were detected and require calendar verification.",
        }
    else:
        deadline_sensitivity = {
            "level": "LOW",
            "basis": "No deadline changes were detected in the supplied report.",
        }

    eligibility_factors = [f for f in factors if f["domain"] in {"ELIGIBILITY", "TURNOVER"}]
    eligibility_impact = {
        "level": "HIGH" if len(eligibility_factors) >= 2 else ("MEDIUM" if eligibility_factors else "LOW"),
        "affected_factor_count": len(eligibility_factors),
        "basis": (
            f"{len(eligibility_factors)} eligibility/financial qualification factor(s) detected."
            if eligibility_factors
            else "No eligibility or turnover modifications detected."
        ),
    }

    complexity_level = "HIGH" if len(domains) >= 4 else ("MEDIUM" if len(domains) >= 2 else "LOW")
    requirement_complexity = {
        "level": complexity_level,
        "distinct_risk_domains": len(domains),
        "total_change_factors": len(factors),
        "basis": f"Detected changes span {len(domains)} distinct risk domain(s).",
    }

    change_severity = {
        "level": risk_assessment.get("risk_category", "Low").upper(),
        "score": score,
        "basis": "Derived from the capped, evidence-backed 0-100 risk scoring model.",
    }

    ambiguous_count = sum(1 for f in factors if f["change_status"] in AMBIGUOUS_STATUSES)
    compliance_difficulty = {
        "level": "HIGH" if (score >= 50 or ambiguous_count >= 2) else ("MEDIUM" if (score >= 25 or ambiguous_count == 1) else "LOW"),
        "ambiguous_factor_count": ambiguous_count,
        "basis": (
            f"{ambiguous_count} ambiguous/unconfirmed requirement(s) and risk score {score}/100."
        ),
    }

    return {
        "tender_id": risk_assessment.get("tender_id", "UPLOADED_TENDER"),
        "analysis_mode": sufficiency["recommended_mode"],
        "data_sufficiency": sufficiency,
        "prediction_type": "PRELIMINARY_BASELINE_INDICATOR",
        "deadline_sensitivity": deadline_sensitivity,
        "supplier_eligibility_impact": eligibility_impact,
        "requirement_complexity": requirement_complexity,
        "change_severity": change_severity,
        "compliance_difficulty": compliance_difficulty,
        "confidence_basis": (
            "Qualitative rule-based assessment derived strictly from detected clause evidence. "
            "No probabilistic confidence percentage is reported because supervised ML training "
            "data is insufficient."
            if not sufficiency["sufficient_for_ml"]
            else "Data threshold met for supervised evaluation."
        ),
        "limitations": [
            "Insights are preliminary decision-support indicators, not verified procurement facts.",
            "Rule-based baselines are used when labeled historical data is insufficient.",
        ],
    }


def analyze_supplier_impact_intelligence(
    tender_report: dict[str, Any],
    risk_assessment: dict[str, Any],
    *,
    supplier_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify supplier-specific impact risks and compliance readiness."""
    factors = risk_assessment.get("risk_factors", [])

    eligibility_changes = [f for f in factors if f["domain"] == "ELIGIBILITY"]
    financial_risks = [f for f in factors if f["domain"] in {"EMD", "TURNOVER"}]
    technical_risks = [f for f in factors if f["domain"] == "TECHNICAL_SPEC"]
    documentation_gaps = [
        f for f in factors if f["domain"] in {"DOCUMENT_REQUIREMENT", "MISSING_OR_AMBIGUOUS"}
    ]

    disqualification_factors: list[dict[str, Any]] = []
    for f in eligibility_changes + financial_risks:
        if f["severity"] in {"HIGH", "CRITICAL"} or f["change_status"] in {"ADDED", "REMOVED"}:
            disqualification_factors.append(
                {
                    "factor_id": f["factor_id"],
                    "category": f["category"],
                    "reason": f["why_detected"],
                    "source_clause": f["source_clause"],
                }
            )

    if isinstance(supplier_profile, dict):
        evidence = supplier_profile.get("evidence", {})
        if isinstance(evidence, dict) and evidence.get("rejected_documents"):
            disqualification_factors.append(
                {
                    "factor_id": "SUPPLIER-REJECTED-EVIDENCE",
                    "category": "Rejected Supplier Evidence",
                    "reason": (
                        f"{len(evidence['rejected_documents'])} rejected evidence document(s) "
                        "recorded in the supplier profile."
                    ),
                    "source_clause": "Supplier profile evidence record",
                }
            )

    if not factors:
        readiness = "INSUFFICIENT_DATA" if not tender_report else "READY_FOR_REVIEW"
    elif disqualification_factors:
        readiness = "HIGH_RISK_OF_NON_COMPLIANCE"
    elif financial_risks or technical_risks or documentation_gaps:
        readiness = "ACTION_REQUIRED"
    else:
        readiness = "READY_FOR_REVIEW"

    return {
        "tender_id": risk_assessment.get("tender_id", "UPLOADED_TENDER"),
        "compliance_readiness": readiness,
        "eligibility_changes": eligibility_changes,
        "financial_qualification_risks": financial_risks,
        "technical_compliance_risks": technical_risks,
        "documentation_gaps": documentation_gaps,
        "potential_disqualification_factors": disqualification_factors,
        "summary_counts": {
            "eligibility_changes": len(eligibility_changes),
            "financial_qualification_risks": len(financial_risks),
            "technical_compliance_risks": len(technical_risks),
            "documentation_gaps": len(documentation_gaps),
            "potential_disqualification_factors": len(disqualification_factors),
        },
        "verified_fact": False,
        "notice": (
            "Preliminary supplier impact indicators only. Verify qualification "
            "criteria and evidence against official tender documents."
        ),
    }


def generate_intelligent_recommendations(
    risk_assessment: dict[str, Any],
    supplier_impact: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Generate strictly evidence-backed recommendations mapped to real risk factors."""
    tender_id = risk_assessment.get("tender_id", "UPLOADED_TENDER")
    factors = risk_assessment.get("risk_factors", [])
    recommendations: list[dict[str, Any]] = []
    seen_domains: set[str] = set()

    ordered = sorted(
        factors,
        key=lambda f: f.get("score_contribution", 0.0),
        reverse=True,
    )

    for factor in ordered:
        domain = factor["domain"]
        if domain in seen_domains:
            continue
        seen_domains.add(domain)

        rule = DOMAIN_RULES[domain]
        priority = "CRITICAL" if factor["severity"] == "CRITICAL" else (
            "HIGH" if factor["severity"] == "HIGH" else "MEDIUM"
        )
        recommendations.append(
            {
                "recommendation_id": _make_id("REC", [tender_id, domain, factor["factor_id"]]),
                "priority": priority,
                "title": rule["recommendation_title"],
                "reason": factor["why_detected"],
                "supporting_evidence": factor["supporting_evidence"],
                "suggested_action": factor["next_action"],
                "related_tender": tender_id,
                "related_clause": factor["source_clause"],
                "related_domain": domain,
                "evidence_verified": False,
            }
        )

    if isinstance(supplier_impact, dict):
        for disq in supplier_impact.get("potential_disqualification_factors", []):
            if disq.get("factor_id") == "SUPPLIER-REJECTED-EVIDENCE":
                recommendations.append(
                    {
                        "recommendation_id": _make_id("REC", [tender_id, "REJECTED_EVIDENCE"]),
                        "priority": "HIGH",
                        "title": "Replace rejected supplier evidence documents",
                        "reason": disq["reason"],
                        "supporting_evidence": {"note": disq["source_clause"]},
                        "suggested_action": (
                            "Upload valid replacement documents addressing reviewer "
                            "rejection notes and resubmit for verification."
                        ),
                        "related_tender": tender_id,
                        "related_clause": disq["source_clause"],
                        "related_domain": "DOCUMENT_REQUIREMENT",
                        "evidence_verified": False,
                    }
                )

    return recommendations


def build_xai_explanations(
    risk_assessment: dict[str, Any],
    predictive_insights: dict[str, Any],
    recommendations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble transparent XAI explanations linking scores, evidence, and actions."""
    rec_by_domain = {r.get("related_domain"): r for r in recommendations}

    factor_explanations = [
        {
            "factor_id": f["factor_id"],
            "what_detected": f["what_detected"],
            "why_detected": f["why_detected"],
            "supporting_clause": f["source_clause"],
            "score_contribution": f["score_contribution"],
            "severity": f["severity"],
            "next_action": (
                rec_by_domain[f["domain"]]["suggested_action"]
                if f["domain"] in rec_by_domain
                else f["next_action"]
            ),
            "verified_fact": False,
        }
        for f in risk_assessment.get("risk_factors", [])
    ]

    return {
        "tender_id": risk_assessment.get("tender_id", "UPLOADED_TENDER"),
        "overall_risk_score": risk_assessment.get("overall_risk_score", 0.0),
        "risk_category": risk_assessment.get("risk_category", "Low"),
        "score_contributions": risk_assessment.get("category_breakdown", {}),
        "factor_explanations": factor_explanations,
        "confidence_basis": predictive_insights.get("confidence_basis", ""),
        "prediction_vs_fact_notice": (
            "All scores, predictions, and recommendations are preliminary "
            "AI decision-support outputs derived from detected clauses — "
            "they are not verified facts or procurement decisions."
        ),
    }


def evaluate_classifier_metrics(
    y_true: list[Any],
    y_pred: list[Any],
    *,
    labels: list[Any] | None = None,
) -> dict[str, Any]:
    """Evaluate precision, recall, F1, and confusion matrix when valid labels exist."""
    if (
        not isinstance(y_true, list)
        or not isinstance(y_pred, list)
        or not y_true
        or len(y_true) != len(y_pred)
    ):
        return {
            "evaluated": False,
            "reason": "Valid, equal-length y_true and y_pred lists are required.",
            "sample_count": 0,
        }

    from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score

    unique_labels = labels if labels is not None else sorted(set(y_true) | set(y_pred))
    precision = float(precision_score(y_true, y_pred, labels=unique_labels, average="macro", zero_division=0))
    recall = float(recall_score(y_true, y_pred, labels=unique_labels, average="macro", zero_division=0))
    f1 = float(f1_score(y_true, y_pred, labels=unique_labels, average="macro", zero_division=0))
    matrix = confusion_matrix(y_true, y_pred, labels=unique_labels).tolist()

    return {
        "evaluated": True,
        "sample_count": len(y_true),
        "labels": [str(x) for x in unique_labels],
        "precision_macro": round(precision, 4),
        "recall_macro": round(recall, 4),
        "f1_macro": round(f1, 4),
        "confusion_matrix": matrix,
        "model_version": MODEL_VERSION,
        "evaluated_at_utc": _utc_now_iso(),
    }


def run_phase3_intelligence(
    tender_report: dict[str, Any],
    *,
    supplier_profile: dict[str, Any] | None = None,
    historical_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute the complete Phase-3 intelligence pipeline safely in memory."""
    risk_assessment = assess_tender_risk(tender_report)
    predictive_insights = generate_predictive_insights(
        tender_report,
        risk_assessment,
        historical_records=historical_records,
    )
    supplier_impact = analyze_supplier_impact_intelligence(
        tender_report,
        risk_assessment,
        supplier_profile=supplier_profile,
    )
    recommendations = generate_intelligent_recommendations(
        risk_assessment,
        supplier_impact=supplier_impact,
    )
    xai = build_xai_explanations(
        risk_assessment,
        predictive_insights,
        recommendations,
    )

    return {
        "tender_id": risk_assessment["tender_id"],
        "risk_assessment": risk_assessment,
        "predictive_insights": predictive_insights,
        "supplier_impact": supplier_impact,
        "recommendations": recommendations,
        "xai": xai,
        "prediction_metadata": risk_assessment["prediction_metadata"],
    }


def load_user_phase3_intelligence(
    user_id: Any,
    *,
    actor_user_id: Any = None,
    report_override: dict[str, Any] | None = None,
    supplier_profile: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Load and analyze strictly the owning user's tender report (RBAC + workspace isolated)."""
    if actor_user_id is not None:
        auth.require_resource_ownership(
            actor_user_id,
            user_id,
            allow_admin=False,
            resource="phase3_ai_intelligence",
        )
        auth.require_permission(actor_user_id, "ai_intelligence_reports")

    if report_override is not None:
        return run_phase3_intelligence(
            report_override,
            supplier_profile=supplier_profile,
        )

    workspace = user_workspace.get_user_workspace(user_id)
    report_path = workspace["analysis_dir"] / "uploaded_tender_report.json"
    if user_workspace.is_link_or_junction(report_path) or not report_path.exists():
        return None

    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

    if not isinstance(data, dict):
        return None

    return run_phase3_intelligence(data, supplier_profile=supplier_profile)


def load_admin_demo_phase3_intelligence(
    actor_user_id: Any,
    *,
    base_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Return Phase-3 intelligence across shared demonstration tenders (admin-only)."""
    auth.require_permission(actor_user_id, "supplier_digital_twin")
    root = user_workspace.BASE_DIR if base_dir is None else Path(base_dir)
    changes_dir = root / "data" / "processed" / "changes"
    report_file = changes_dir / "ai_intelligence_report.json"
    if not report_file.exists():
        return []

    try:
        records = json.loads(report_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []

    if not isinstance(records, list):
        return []

    results: list[dict[str, Any]] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        direction = rec.get("change_direction", {})
        normalized_report = {
            "tender_id": rec.get("tender_id", "UNKNOWN"),
            "change_direction": [direction] if isinstance(direction, dict) else [],
            "advanced_comparison": {"records": []},
        }
        results.append(
            run_phase3_intelligence(
                normalized_report,
                historical_records=records,
            )
        )
    return results
