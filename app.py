
from pathlib import Path
from io import BytesIO
from xml.sax.saxutils import escape
import json
import base64
import subprocess
import sys
from datetime import datetime

import pandas as pd
import streamlit as st
from src.authentication import (
    render_auth_page,
    logout_user,
    require_authenticated_user,
    require_admin,
    has_permission,
    require_permission,
    get_allowed_navigation_pages,
    require_page_access,
    list_users_for_admin,
    set_user_role,
    set_user_active_status,
    admin_revoke_user_sessions,
    get_security_audit_logs,
    check_security_audit_integrity,
    ROLE_ADMIN,
    ROLE_USER,
)

from src.user_workspace import (
    MAX_TENDER_PDF_BYTES,
    atomic_write_bytes,
    atomic_write_json,
    initialize_user_workspace,
    resolve_path_within,
    sanitize_filename,
    validate_user_id,
    workspace_lock,
)

from src.user_action_planner import (
    get_user_action_plan,
    update_user_action_status
)

from src.supplier_digital_twin import (
    load_supplier_profile,
    load_tender_requirements,
    evaluate_supplier_for_tender,
    calculate_supplier_specific_impact,
    validate_supplier_profile
)

from src.supplier_evidence_manager import (
    save_uploaded_evidence,
    update_evidence_tracking,
    verify_evidence_document,
    save_supplier_profile_record,
    load_supplier_profile_record,
    verify_evidence_integrity,
    resolve_user_evidence_file,
    check_evidence_expiry,
    check_evidence_renewal,
    record_evidence_renewal
)

from src.supplier_improvement_recommender import (
    generate_supplier_improvements
)

from src.phase3_ai_intelligence import (
    load_admin_demo_phase3_intelligence,
    load_user_phase3_intelligence,
)

from src.phase4_document_intelligence import (
    check_tesseract_availability,
    export_clauses_csv_bytes,
    export_comparison_csv_bytes,
    export_tables_csv_bytes,
    load_user_phase4_intelligence,
    run_user_phase4_pipeline,
)

from src.phase5_predictive_intelligence import (
    load_admin_demo_phase5_intelligence,
    load_user_phase5_intelligence,
)

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle
)


# ============================================================
# PROJECT CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

CHANGE_DIR = BASE_DIR / "data" / "processed" / "changes"
UPLOAD_DIR = BASE_DIR / "data" / "raw" / "uploads"
UPLOAD_ANALYSIS_DIR = (
    BASE_DIR / "data" / "processed" / "uploads" / "analysis"
)

REPORT_FILE = CHANGE_DIR / "ai_intelligence_report.json"
EXECUTIVE_FILE = CHANGE_DIR / "project_executive_summary.json"
UPLOADED_REPORT_FILE = UPLOAD_ANALYSIS_DIR / "uploaded_tender_report.json"

ORIGINAL_UPLOAD = UPLOAD_DIR / "original_tender.pdf"
REVISED_UPLOAD = UPLOAD_DIR / "revised_corrigendum.pdf"

st.set_page_config(
    page_title="TENDER AI | Intelligence Platform",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ============================================================
# AUTHENTICATION GATE
# ============================================================

if not render_auth_page():
    st.stop()

session_candidate = st.session_state.get("current_user", {})
raw_session_user_id = (
    st.session_state.get("session_user_id")
    if st.session_state.get("session_user_id") is not None
    else (session_candidate.get("id") if isinstance(session_candidate, dict) else None)
)

try:
    verified_user = require_authenticated_user(raw_session_user_id)
except PermissionError:
    logout_user()
    st.stop()

# Always overwrite session identity/role with fresh trusted database values.
st.session_state["current_user"] = verified_user
st.session_state["session_user_id"] = verified_user["id"]

USER_ID = str(verified_user["id"])
is_admin = has_permission(USER_ID, "shared_action_planner") and verified_user["role"] == ROLE_ADMIN

# Clear sensitive cached state whenever authenticated identity changes.
if st.session_state.get("active_verified_user_id") != USER_ID:
    for cache_key in (
        "digital_twin_cache_owner",
        "digital_twin_evaluation",
        "digital_twin_tender_impact",
        "digital_twin_supplier_profile",
        "digital_twin_improvements",
        "digital_twin_selected_tender",
        "confirm_replace_tender_pair",
    ):
        st.session_state.pop(cache_key, None)
    st.session_state["active_verified_user_id"] = USER_ID

USER_WORKSPACE = initialize_user_workspace(USER_ID)

USER_UPLOAD_DIR = USER_WORKSPACE["upload_dir"]
USER_PROCESSED_DIR = USER_WORKSPACE["processed_dir"]
USER_CLAUSE_DIR = USER_WORKSPACE["clause_dir"]
USER_ANALYSIS_DIR = USER_WORKSPACE["analysis_dir"]

USER_ORIGINAL_UPLOAD = USER_UPLOAD_DIR / "original_tender.pdf"
USER_REVISED_UPLOAD = USER_UPLOAD_DIR / "revised_corrigendum.pdf"

USER_UPLOADED_REPORT_FILE = (
    USER_ANALYSIS_DIR / "uploaded_tender_report.json"
)

# ============================================================
# DATA LOADING
# ============================================================

def load_json(path):
    if not path.exists():
        return None

    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return None


if is_admin:
    reports = load_json(REPORT_FILE)
    executive = load_json(EXECUTIVE_FILE)
else:
    reports = []
    executive = {}

uploaded_report = load_json(USER_UPLOADED_REPORT_FILE)
using_legacy_uploaded_report = False

if is_admin and not uploaded_report:
    uploaded_report = load_json(UPLOADED_REPORT_FILE)
    using_legacy_uploaded_report = bool(uploaded_report)
if not isinstance(reports, list):
    reports = []

if not isinstance(executive, dict):
    executive = {}

if not isinstance(uploaded_report, dict):
    uploaded_report = {}


# ============================================================
# PDF REPORT GENERATOR
# ============================================================

def format_label(value):
    return str(value).replace("_", " ").title()


def format_value(value):
    if value is None:
        return "N/A"

    if isinstance(value, bool):
        return "Yes" if value else "No"

    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2)

    return str(value)


def add_pdf_content(story, data, styles, level=0):
    """
    Convert nested JSON data into readable PDF sections.
    """

    if isinstance(data, dict):

        for key, value in data.items():

            label = format_label(key)

            if isinstance(value, dict):
                story.append(Spacer(1, 5))
                story.append(
                    Paragraph(
                        escape(label),
                        styles["SectionHeading"]
                    )
                )
                add_pdf_content(story, value, styles, level + 1)

            elif isinstance(value, list):

                story.append(Spacer(1, 5))
                story.append(
                    Paragraph(
                        escape(f"{label} ({len(value)} items)"),
                        styles["SectionHeading"]
                    )
                )

                if not value:
                    story.append(
                        Paragraph("No records available.", styles["BodyText"])
                    )

                else:
                    for index, item in enumerate(value, start=1):

                        if isinstance(item, (dict, list)):
                            story.append(
                                Paragraph(
                                    escape(f"Record {index}"),
                                    styles["SubHeading"]
                                )
                            )
                            add_pdf_content(
                                story,
                                item,
                                styles,
                                level + 1
                            )
                        else:
                            text = escape(format_value(item))
                            story.append(
                                Paragraph(
                                    f"• {text}",
                                    styles["BodyText"]
                                )
                            )

            else:
                text = escape(format_value(value))
                text = text.replace("\n", "<br/>")

                story.append(
                    Paragraph(
                        f"<b>{escape(label)}:</b> {text}",
                        styles["BodyText"]
                    )
                )

    elif isinstance(data, list):

        for index, item in enumerate(data, start=1):
            story.append(
                Paragraph(
                    escape(f"Record {index}"),
                    styles["SubHeading"]
                )
            )
            add_pdf_content(story, item, styles, level + 1)

    else:
        story.append(
            Paragraph(
                escape(format_value(data)),
                styles["BodyText"]
            )
        )


def generate_pdf_report(title, data):
    """
    Generate a downloadable PDF report from project JSON data.
    """

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm
    )

    styles = getSampleStyleSheet()

    styles.add(
        ParagraphStyle(
            name="ReportTitle",
            parent=styles["Title"],
            fontSize=20,
            leading=25,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#17365D"),
            spaceAfter=12
        )
    )

    styles.add(
        ParagraphStyle(
            name="SectionHeading",
            parent=styles["Heading2"],
            fontSize=12,
            leading=16,
            textColor=colors.HexColor("#174A7E"),
            spaceBefore=9,
            spaceAfter=5
        )
    )

    styles.add(
        ParagraphStyle(
            name="SubHeading",
            parent=styles["Heading3"],
            fontSize=10,
            leading=13,
            textColor=colors.HexColor("#333333"),
            spaceBefore=5,
            spaceAfter=3
        )
    )

    styles["BodyText"].fontSize = 8.5
    styles["BodyText"].leading = 12
    styles["BodyText"].spaceAfter = 4

    story = []

    story.append(
        Paragraph(
            escape(title),
            styles["ReportTitle"]
        )
    )

    story.append(
        Paragraph(
            "TENDER AI | Intelligent Tender Change & Bid Impact Platform",
            styles["BodyText"]
        )
    )

    story.append(Spacer(1, 10))

    story.append(
        Paragraph(
            "Report contents",
            styles["SectionHeading"]
        )
    )

    add_pdf_content(story, data, styles)

    story.append(Spacer(1, 15))

    story.append(
        Paragraph(
            "<b>Important:</b> AI-generated findings are preliminary. "
            "Verify all changes, dates, page references and supplier "
            "actions against the official tender documents.",
            styles["BodyText"]
        )
    )

    def add_page_number(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawString(
            18 * mm,
            10 * mm,
            "TENDER AI - Preliminary Analysis Report"
        )
        canvas.drawRightString(
            A4[0] - 18 * mm,
            10 * mm,
            f"Page {doc.page}"
        )
        canvas.restoreState()

    document.build(
        story,
        onFirstPage=add_page_number,
        onLaterPages=add_page_number
    )

    buffer.seek(0)
    return buffer.getvalue()


# ============================================================
# CUSTOM CSS
# ============================================================

st.markdown("""
<style>
.main {
    background-color: #f5f7fb;
}

.block-container {
    padding-top: 2rem;
    padding-bottom: 2rem;
}

[data-testid="stSidebar"] {
    background-color: #101827;
}

[data-testid="stSidebar"] * {
    color: white;
}

.header-text {
    font-size: 30px;
    font-weight: 700;
    color: #172554;
}

.sub-text {
    color: #64748b;
    font-size: 15px;
}
</style>
""", unsafe_allow_html=True)


# ============================================================
# HELPER FUNCTIONS
# ============================================================

def get_existing_summary():

    directions = [
        r.get("change_direction", {}).get("direction")
        for r in reports
    ]

    impacts = [
        r.get("supplier_impact", {}).get("impact_level")
        for r in reports
    ]

    return {
        "total": len(reports),
        "postponed": directions.count("POSTPONED"),
        "advanced": directions.count("ADVANCED"),
        "high": impacts.count("HIGH"),
        "medium": impacts.count("MEDIUM"),
        "manual": impacts.count("MANUAL_REVIEW")
    }


def create_report_table():

    rows = []

    for report in reports:

        change = report.get("change_detection", {})
        direction = report.get("change_direction", {})
        impact = report.get("supplier_impact", {})
        semantic = report.get("semantic_matching", {})

        rows.append({
            "Tender ID": report.get("tender_id", "N/A"),
            "Change": change.get("change_status", "N/A"),
            "Direction": direction.get("direction", "N/A"),
            "Impact": impact.get("impact_level", "N/A"),
            "Original Page": semantic.get("original_page", "N/A"),
            "Revised Page": semantic.get("revised_page", "N/A")
        })

    return pd.DataFrame(rows)


def is_valid_pdf(uploaded_file):

    if uploaded_file is None:
        return False

    try:
        sanitize_filename(
            getattr(uploaded_file, "name", ""),
            allowed_extensions={".pdf"}
        )
    except ValueError:
        return False

    data = uploaded_file.getvalue()

    if not data or len(data) > MAX_TENDER_PDF_BYTES:
        return False

    if b"%PDF-" not in data[:1024]:
        return False

    try:
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as document:
            return len(document) >= 1
    except Exception:
        return False


def run_project_script(script_name, user_id):

    allowed_scripts = {
        "process_uploaded_pair.py",
        "segment_uploaded_pair.py",
        "analyze_uploaded_pair.py"
    }

    if script_name not in allowed_scripts:
        st.error("Unauthorized project script.")
        return False

    if not user_id:
        st.error("Authenticated user ID is required.")
        return False

    try:
        validated_user_id = validate_user_id(user_id)

        script_path = (
            BASE_DIR / "src" / script_name
        ).resolve()

        allowed_dir = (
            BASE_DIR / "src"
        ).resolve()

        if not script_path.is_relative_to(allowed_dir):
            st.error("Invalid script path.")
            return False

        if not script_path.is_file():
            st.error(f"Script not found: {script_name}")
            return False

        result = subprocess.run(
            [
                sys.executable,
                str(script_path),
                "--user-id",
                validated_user_id
            ],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300
        )

        if result.stdout:
            st.code(result.stdout)

        if result.returncode != 0:
            st.error(f"{script_name} failed.")

            if result.stderr:
                st.code(result.stderr)

            return False

        return True

    except subprocess.TimeoutExpired:
        st.error(f"{script_name} timed out.")
        return False

    except (OSError, ValueError) as error:
        st.error(f"Project script execution failed: {error}")
        return False


def get_uploaded_date_comparison():

    comparisons = uploaded_report.get("date_comparisons", [])

    return comparisons if isinstance(comparisons, list) else []


def get_uploaded_directions():

    directions = uploaded_report.get("change_direction", [])

    return directions if isinstance(directions, list) else []


def get_uploaded_impacts():

    impacts = uploaded_report.get("supplier_impact", [])

    return impacts if isinstance(impacts, list) else []



def show_uploaded_analysis():

    if not uploaded_report:
        st.info("No uploaded tender analysis is available yet.")
        return

    comparisons = get_uploaded_date_comparison()
    directions = get_uploaded_directions()
    impacts = get_uploaded_impacts()

    direction = directions[0] if directions else {}
    comparison = comparisons[0] if comparisons else {}
    impact = impacts[0] if impacts else {}

    st.subheader("Uploaded Tender Analysis")

    c1, c2, c3, c4 = st.columns(4)

    c1.metric(
        "Semantic Matches",
        uploaded_report.get("semantic_matches", 0)
    )

    c2.metric(
        "Change Status",
        comparison.get("change_status", "N/A")
    )

    c3.metric(
        "Direction",
        direction.get("direction", "N/A")
    )

    c4.metric(
        "Supplier Impact",
        impact.get("impact_level", "N/A")
    )

    st.info(
        "Uploaded tender analysis is separate from the five "
        "existing project tenders."
    )

    # --------------------------------------------------------
    # ADVANCED TENDER COMPARISON
    # --------------------------------------------------------

    advanced = uploaded_report.get("advanced_comparison", {})
    advanced_records = advanced.get("records", [])
    status_summary = advanced.get("status_summary", {})

    st.divider()
    st.subheader("Advanced Tender Comparison")

    if advanced_records:

        total_records = advanced.get(
            "total_records",
            len(advanced_records)
        )

        st.metric("Total Comparison Records", total_records)

        meaningful_statuses = [
            "ADDED",
            "MODIFIED",
            "REMOVED",
            "UNCHANGED",
            "NOT_MENTIONED_IN_CORRIGENDUM",
            "REQUIRES_MANUAL_REVIEW"
        ]

        metric_columns = st.columns(3)

        for index, status in enumerate(meaningful_statuses):

            if status in status_summary:

                metric_columns[index % 3].metric(
                    status.replace("_", " ").title(),
                    status_summary[status]
                )

        metadata_count = status_summary.get("METADATA_IGNORED", 0)

        if metadata_count:
            st.caption(
                f"Document metadata excluded from comparison: "
                f"{metadata_count}"
            )

        st.markdown("**Comparison Records**")

        display_records = []

        for record in advanced_records:

            if record.get("change_status") == "METADATA_IGNORED":
                continue

            display_records.append({
                "Status": record.get("change_status", "N/A"),
                "Original Page": record.get("original_page", "N/A"),
                "Revised Page": record.get("revised_page", "N/A"),
                "Original Evidence": record.get(
    "original_evidence",
    record.get("original_text", "N/A")
),
"Revised Evidence": record.get(
    "revised_evidence",
    record.get("revised_text", "N/A")
),
                "Similarity Score": record.get("similarity_score", 0),
                "Reason": record.get("reason", "N/A"),
                "Verification": record.get(
                    "decision_status",
                    "N/A"
                )
            })

        if display_records:

            st.dataframe(
                pd.DataFrame(display_records),
                width="stretch",
                hide_index=True
            )

        with st.expander("View Complete Advanced Comparison JSON"):
            st.json(advanced_records)

    else:

        st.info("No advanced comparison records are available.")

    st.divider()

    # --------------------------------------------------------
    # ORIGINAL VS REVISED EVIDENCE
    # --------------------------------------------------------

    if comparison:

        st.subheader("Original vs Revised Evidence")

        left, right = st.columns(2)

        with left:
            st.markdown("**Original Tender Evidence**")
            st.write("Value:", comparison.get("original_value", "N/A"))
            st.write("Page:", comparison.get("original_page", "N/A"))

        with right:
            st.markdown("**Revised Corrigendum Evidence**")
            st.write("Value:", comparison.get("revised_value", "N/A"))
            st.write("Page:", comparison.get("revised_page", "N/A"))

    # --------------------------------------------------------
    # CHANGE DIRECTION
    # --------------------------------------------------------

    if direction:

        st.subheader("Detected Change")

        a, b, c = st.columns(3)

        a.metric(
            "Change Status",
            direction.get("change_status", "N/A")
        )

        b.metric(
            "Direction",
            direction.get("direction", "N/A")
        )

        c.metric(
            "Time Difference",
            f'{direction.get("difference_hours", "N/A")} hours'
        )

    # --------------------------------------------------------
    # SUPPLIER IMPACT
    # --------------------------------------------------------

    if impact:

        st.subheader("Supplier Impact")

        st.write("**Field:**", impact.get("field", "N/A"))

        st.write(
            "**Impact Level:**",
            impact.get("impact_level", "N/A")
        )

        st.write(
            "**Impact Explanation:**",
            impact.get("supplier_impact", "N/A")
        )

        st.write(
            "**Recommended Action:**",
            impact.get("recommended_action", "N/A")
        )

        st.write(
            "**Decision Status:**",
            impact.get("decision_status", "N/A")
        )

    st.warning(
        "All AI-generated results are preliminary and require "
        "official document verification."
    )



summary = get_existing_summary()


# ============================================================
# SIDEBAR
# ============================================================

st.sidebar.title("📊 TENDER AI")

st.sidebar.caption(
    "Intelligent Tender Change & Bid Impact Platform"
)

current_user = verified_user

st.sidebar.caption(
    f"Signed in as: {current_user.get('full_name', 'User')}"
)

if st.sidebar.button("Logout", width="stretch"):
    logout_user()

st.sidebar.divider()

navigation_pages = get_allowed_navigation_pages(USER_ID)

if not navigation_pages:
    st.error("No authorized pages are available for your account.")
    st.stop()

page = st.sidebar.radio(
    "NAVIGATION",
    navigation_pages
)

try:
    require_page_access(USER_ID, page)
except PermissionError as auth_error:
    st.error(f"Access denied: {auth_error}")
    st.stop()

st.sidebar.divider()

st.sidebar.caption("PROJECT STATUS")
st.sidebar.success("AI Pipeline Available")
st.sidebar.caption("Current version: Phase 5G")

if uploaded_report:
    st.sidebar.success("Uploaded Analysis Completed")


# ============================================================
# PAGE 1 — DASHBOARD
# ============================================================

if page == "Dashboard":

    st.markdown(
        '<div class="header-text">TENDER AI Dashboard</div>',
        unsafe_allow_html=True
    )

    st.markdown(
        '<div class="sub-text">Monitor tender changes and understand their impact on suppliers.</div>',
        unsafe_allow_html=True
    )

    st.divider()

    if reports:

        c1, c2, c3, c4 = st.columns(4)

        c1.metric("Total Tenders", summary["total"])
        c2.metric("Postponed", summary["postponed"])
        c3.metric("Advanced", summary["advanced"])
        c4.metric("High Impact", summary["high"])

        st.divider()

        st.subheader("Existing Tender Dataset")

        a, b, c = st.columns(3)

        a.metric("Medium Impact", summary["medium"])
        b.metric("High Impact", summary["high"])
        c.metric("Manual Review", summary["manual"])

        st.subheader("Existing Tender Reports")

        st.dataframe(
            create_report_table(),
            width="stretch",
            hide_index=True
        )

    else:
        st.warning("Existing tender reports are not available.")

    st.divider()

    show_uploaded_analysis()

    # --------------------------------------------------------
    # PHASE-4 DOCUMENT INTELLIGENCE SUMMARY & EXPORTS
    # --------------------------------------------------------

    phase4_bundle = load_user_phase4_intelligence(USER_ID, actor_user_id=USER_ID)
    if phase4_bundle:
        st.divider()
        st.subheader("Phase-4 Document Intelligence & Quality Validation")

        oq = phase4_bundle.get("original_quality", {})
        rq = phase4_bundle.get("revised_quality", {})
        comp = phase4_bundle.get("multilevel_comparison", {})
        orig_doc = phase4_bundle.get("original_document", {})
        rev_doc = phase4_bundle.get("revised_document", {})

        q1, q2, q3, q4 = st.columns(4)
        q1.metric("Original Quality Score", f"{oq.get('quality_score', 0)} / 100")
        q2.metric("Revised Quality Score", f"{rq.get('quality_score', 0)} / 100")
        q3.metric("Extracted Clauses (Orig / Rev)", f"{oq.get('extracted_clauses', 0)} / {rq.get('extracted_clauses', 0)}")
        q4.metric("Extracted Tables (Orig / Rev)", f"{oq.get('extracted_tables', 0)} / {rq.get('extracted_tables', 0)}")

        o1, o2, o3, o4 = st.columns(4)
        o1.metric("Original Pages", oq.get("total_pages", 0))
        o2.metric("Revised Pages", rq.get("total_pages", 0))
        o3.metric("OCR Pages (Orig / Rev)", f"{oq.get('ocr_processed_pages', 0)} / {rq.get('ocr_processed_pages', 0)}")
        o4.metric("Manual Review Needed", "Yes" if (oq.get("manual_review_required") or rq.get("manual_review_required")) else "No")

        all_warnings = list(oq.get("warnings", [])) + list(rq.get("warnings", []))
        if all_warnings:
            with st.expander(f"Document Quality & OCR Warnings ({len(all_warnings)})"):
                for w in all_warnings:
                    st.warning(w)

        st.markdown("**Multi-Level Comparison Summary**")
        clause_status = comp.get("clause_level", {}).get("status_summary", {})
        if clause_status:
            st.bar_chart(pd.Series(clause_status))

        comparisons = comp.get("clause_level", {}).get("comparisons", [])
        if comparisons:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Status": c.get("change_status"),
                            "Similarity": c.get("similarity_score"),
                            "Type": c.get("clause_type"),
                            "Orig Page": c.get("original_page"),
                            "Rev Page": c.get("revised_page"),
                            "Original Text": (c.get("original_text") or "")[:180],
                            "Revised Text": (c.get("revised_text") or "")[:180],
                        }
                        for c in comparisons
                    ]
                ),
                width="stretch",
                hide_index=True,
            )

        table_diffs = comp.get("table_level", {}).get("diffs", [])
        if table_diffs:
            with st.expander(f"Table-Level Comparison ({len(table_diffs)} diffs)"):
                st.json(table_diffs)

        st.markdown("**Structured Exports**")
        combined_clauses = list(orig_doc.get("clauses", [])) + list(rev_doc.get("clauses", []))
        combined_tables = list(orig_doc.get("tables", [])) + list(rev_doc.get("tables", []))
        e1, e2, e3, e4 = st.columns(4)
        with e1:
            st.download_button(
                "Export Clauses CSV",
                data=export_clauses_csv_bytes(combined_clauses),
                file_name="phase4_extracted_clauses.csv",
                mime="text/csv",
                key="p4_export_clauses",
            )
        with e2:
            st.download_button(
                "Export Tables CSV",
                data=export_tables_csv_bytes(combined_tables),
                file_name="phase4_extracted_tables.csv",
                mime="text/csv",
                key="p4_export_tables",
            )
        with e3:
            st.download_button(
                "Export Comparison CSV",
                data=export_comparison_csv_bytes(comp),
                file_name="phase4_comparison.csv",
                mime="text/csv",
                key="p4_export_comparison",
            )
        with e4:
            st.download_button(
                "Export Quality JSON",
                data=json.dumps({"original_quality": oq, "revised_quality": rq}, indent=2),
                file_name="phase4_quality_report.json",
                mime="application/json",
                key="p4_export_quality",
            )


# ============================================================
# PAGE 2 — UPLOAD & COMPARE
# ============================================================

elif page == "Upload & Compare":

    st.title("Upload Tender Documents")

    st.write(
        "Upload one original tender PDF and its corresponding "
        "revised tender or corrigendum PDF."
    )

    st.info("Both uploaded files must be valid PDF documents.")

    st.divider()

    left, right = st.columns(2)

    with left:

        st.subheader("1. Original Tender")

        original_file = st.file_uploader(
            "Choose Original Tender PDF",
            type=["pdf"],
            key="original_pdf"
        )

        if original_file:

            st.success("Original PDF selected")
            st.write("Filename:", original_file.name)
            st.write("Size:", f"{original_file.size / 1024:.2f} KB")

    with right:

        st.subheader("2. Revised Tender / Corrigendum")

        revised_file = st.file_uploader(
            "Choose Revised PDF",
            type=["pdf"],
            key="revised_pdf"
        )

        if revised_file:

            st.success("Revised PDF selected")
            st.write("Filename:", revised_file.name)
            st.write("Size:", f"{revised_file.size / 1024:.2f} KB")

    st.divider()

    max_pdf_mb = MAX_TENDER_PDF_BYTES // (1024 * 1024)
    pair_exists = (
        USER_ORIGINAL_UPLOAD.exists()
        or USER_REVISED_UPLOAD.exists()
    )

    if original_file is None or revised_file is None:

        st.warning("Please upload both PDF documents.")

    elif (
        original_file.size > MAX_TENDER_PDF_BYTES
        or revised_file.size > MAX_TENDER_PDF_BYTES
    ):

        st.error(
            f"Each tender PDF must be {max_pdf_mb} MB or smaller."
        )

    elif not is_valid_pdf(original_file) or not is_valid_pdf(revised_file):

        st.error("Invalid PDF detected. Please select valid PDF files.")

    else:

        st.success("Both PDF documents passed validation.")

        confirm_replace = True
        if pair_exists:
            confirm_replace = st.checkbox(
                "Replace my existing saved tender pair and clear previous "
                "generated analysis outputs",
                key="confirm_replace_tender_pair"
            )

        if st.button(
            "Validate and Save Tender Pair",
            type="primary",
            width="stretch",
            disabled=not confirm_replace
        ):

            with workspace_lock(USER_ID, "processing"):
                USER_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

                atomic_write_bytes(
                    USER_ORIGINAL_UPLOAD,
                    original_file.getvalue(),
                    allowed_dir=USER_UPLOAD_DIR
                )
                atomic_write_bytes(
                    USER_REVISED_UPLOAD,
                    revised_file.getvalue(),
                    allowed_dir=USER_UPLOAD_DIR
                )

                if pair_exists:
                    for stale_dir in (
                        USER_PROCESSED_DIR,
                        USER_CLAUSE_DIR,
                        USER_ANALYSIS_DIR
                    ):
                        if stale_dir.exists() and stale_dir.is_dir():
                            for stale_file in stale_dir.iterdir():
                                if stale_file.is_file():
                                    stale_file.unlink(missing_ok=True)

                    stale_plan = (
                        USER_WORKSPACE["action_plan_dir"]
                        / "user_action_plan.json"
                    )
                    if stale_plan.exists() and stale_plan.is_file():
                        stale_plan.unlink(missing_ok=True)

            st.success("Tender pair saved securely to your workspace!")

            st.write("Original file:", "original_tender.pdf")
            st.write("Revised file:", "revised_corrigendum.pdf")

    st.divider()

    st.subheader("Run Uploaded Tender AI Analysis")

    if USER_ORIGINAL_UPLOAD.exists() and USER_REVISED_UPLOAD.exists():

        st.success("A saved tender pair is available.")

        if st.button(
            "Extract, Process and Analyze Tender",
            type="primary",
            width="stretch"
        ):

            scripts = [
                "process_uploaded_pair.py",
                "segment_uploaded_pair.py",
                "analyze_uploaded_pair.py"
            ]

            success = True

            with st.spinner("Processing uploaded tender documents..."):

                for script in scripts:

                    st.write(f"Running: {script}")

                    if not run_project_script(script, user_id=USER_ID):
                        success = False
                        break

            if success:

                st.success("Uploaded tender AI analysis completed!")

                st.rerun()

        if st.button(
            "Run Phase-4 Document Intelligence (PDF / OCR / Tables / Quality)",
            width="stretch",
            key="run_phase4_btn",
        ):
            tess_status = check_tesseract_availability()
            if not tess_status["available"]:
                st.warning(
                    "Tesseract OCR binary is unavailable in this environment. "
                    "Text-based PDFs, tables, and clauses will be extracted normally; "
                    "scanned pages will be flagged for manual review."
                )
            try:
                with st.spinner("Running Phase-4 document intelligence..."):
                    run_user_phase4_pipeline(
                        USER_ID,
                        actor_user_id=USER_ID,
                        enable_ocr=True,
                    )
                st.success("Phase-4 Document Intelligence completed! View results in Tender Analysis.")
            except (PermissionError, FileNotFoundError, ValueError) as p4_err:
                st.error(f"Phase-4 processing failed: {p4_err}")

    else:

        st.warning(
            "Save an original and revised PDF pair before running analysis."
        )

    if uploaded_report:

        st.divider()

        st.success("Latest uploaded tender analysis is available.")

        st.write(
            "Processing status:",
            uploaded_report.get("processing_status", "N/A")
        )


# ============================================================
# PAGE 3 — TENDER ANALYSIS
# ============================================================

elif page == "Tender Analysis":

    st.title("Tender Analysis")

    if not reports:

        st.warning("No existing tender reports available.")

    else:

        tender_ids = [
            report.get("tender_id")
            for report in reports
            if report.get("tender_id")
        ]

        selected = st.selectbox("Select Tender", tender_ids)

        report = next(
            r for r in reports
            if r.get("tender_id") == selected
        )

        change = report.get("change_detection", {})
        semantic = report.get("semantic_matching", {})
        direction = report.get("change_direction", {})
        impact = report.get("supplier_impact", {})

        st.divider()
        st.subheader(selected)

        c1, c2, c3 = st.columns(3)

        c1.metric("Change Status", change.get("change_status", "N/A"))
        c2.metric("Direction", direction.get("direction", "N/A"))

        c3.metric(
            "Time Difference",
            f'{direction.get("difference_hours", "N/A")} hours'
        )

        st.divider()
        st.subheader("Original vs Revised Values")

        left, right = st.columns(2)

        with left:

            st.markdown("**Original Tender**")
            st.write(change.get("original_value", "N/A"))
            st.write("Page:", semantic.get("original_page", "N/A"))

        with right:

            st.markdown("**Revised Corrigendum**")
            st.write(change.get("revised_value", "N/A"))
            st.write("Page:", semantic.get("revised_page", "N/A"))

        st.divider()
        st.subheader("Detected Fields")

        st.write(semantic.get("revised_fields", []))

        st.subheader("Recommended Supplier Action")

        st.write(impact.get("recommended_action", "N/A"))

        if report.get("verification", {}).get(
            "additional_date_review_required"
        ):

            st.warning(
                "Additional date information requires manual verification."
            )

    st.divider()

    show_uploaded_analysis()

    # --------------------------------------------------------
    # PHASE-4 DOCUMENT INTELLIGENCE SUMMARY & EXPORTS
    # --------------------------------------------------------

    phase4_bundle = load_user_phase4_intelligence(USER_ID, actor_user_id=USER_ID)
    if phase4_bundle:
        st.divider()
        st.subheader("Phase-4 Document Intelligence & Quality Validation")

        oq = phase4_bundle.get("original_quality", {})
        rq = phase4_bundle.get("revised_quality", {})
        comp = phase4_bundle.get("multilevel_comparison", {})
        orig_doc = phase4_bundle.get("original_document", {})
        rev_doc = phase4_bundle.get("revised_document", {})

        q1, q2, q3, q4 = st.columns(4)
        q1.metric("Original Quality Score", f"{oq.get('quality_score', 0)} / 100")
        q2.metric("Revised Quality Score", f"{rq.get('quality_score', 0)} / 100")
        q3.metric("Extracted Clauses (Orig / Rev)", f"{oq.get('extracted_clauses', 0)} / {rq.get('extracted_clauses', 0)}")
        q4.metric("Extracted Tables (Orig / Rev)", f"{oq.get('extracted_tables', 0)} / {rq.get('extracted_tables', 0)}")

        o1, o2, o3, o4 = st.columns(4)
        o1.metric("Original Pages", oq.get("total_pages", 0))
        o2.metric("Revised Pages", rq.get("total_pages", 0))
        o3.metric("OCR Pages (Orig / Rev)", f"{oq.get('ocr_processed_pages', 0)} / {rq.get('ocr_processed_pages', 0)}")
        o4.metric("Manual Review Needed", "Yes" if (oq.get("manual_review_required") or rq.get("manual_review_required")) else "No")

        all_warnings = list(oq.get("warnings", [])) + list(rq.get("warnings", []))
        if all_warnings:
            with st.expander(f"Document Quality & OCR Warnings ({len(all_warnings)})"):
                for w in all_warnings:
                    st.warning(w)

        st.markdown("**Multi-Level Comparison Summary**")
        clause_status = comp.get("clause_level", {}).get("status_summary", {})
        if clause_status:
            st.bar_chart(pd.Series(clause_status))

        comparisons = comp.get("clause_level", {}).get("comparisons", [])
        if comparisons:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Status": c.get("change_status"),
                            "Similarity": c.get("similarity_score"),
                            "Type": c.get("clause_type"),
                            "Orig Page": c.get("original_page"),
                            "Rev Page": c.get("revised_page"),
                            "Original Text": (c.get("original_text") or "")[:180],
                            "Revised Text": (c.get("revised_text") or "")[:180],
                        }
                        for c in comparisons
                    ]
                ),
                width="stretch",
                hide_index=True,
            )

        table_diffs = comp.get("table_level", {}).get("diffs", [])
        if table_diffs:
            with st.expander(f"Table-Level Comparison ({len(table_diffs)} diffs)"):
                st.json(table_diffs)

        st.markdown("**Structured Exports**")
        combined_clauses = list(orig_doc.get("clauses", [])) + list(rev_doc.get("clauses", []))
        combined_tables = list(orig_doc.get("tables", [])) + list(rev_doc.get("tables", []))
        e1, e2, e3, e4 = st.columns(4)
        with e1:
            st.download_button(
                "Export Clauses CSV",
                data=export_clauses_csv_bytes(combined_clauses),
                file_name="phase4_extracted_clauses.csv",
                mime="text/csv",
                key="p4_export_clauses",
            )
        with e2:
            st.download_button(
                "Export Tables CSV",
                data=export_tables_csv_bytes(combined_tables),
                file_name="phase4_extracted_tables.csv",
                mime="text/csv",
                key="p4_export_tables",
            )
        with e3:
            st.download_button(
                "Export Comparison CSV",
                data=export_comparison_csv_bytes(comp),
                file_name="phase4_comparison.csv",
                mime="text/csv",
                key="p4_export_comparison",
            )
        with e4:
            st.download_button(
                "Export Quality JSON",
                data=json.dumps({"original_quality": oq, "revised_quality": rq}, indent=2),
                file_name="phase4_quality_report.json",
                mime="application/json",
                key="p4_export_quality",
            )


# ============================================================
# PAGE 4 — SUPPLIER IMPACT
# ============================================================

elif page == "Supplier Impact":

    st.title("Supplier Impact Analysis")

    if reports:

        st.subheader("Existing Tender Dataset")

        impact_values = [
            report.get("supplier_impact", {}).get("impact_level", "N/A")
            for report in reports
        ]

        impact_df = pd.DataFrame({
            "Impact Level": ["HIGH", "MEDIUM", "MANUAL_REVIEW"],
            "Tenders": [
                impact_values.count("HIGH"),
                impact_values.count("MEDIUM"),
                impact_values.count("MANUAL_REVIEW")
            ]
        })

        st.bar_chart(
            impact_df.set_index("Impact Level")
        )

        for report in reports:

            impact = report.get("supplier_impact", {})

            with st.expander(
                str(report.get("tender_id", "Unknown"))
                + " - "
                + str(impact.get("impact_level", "N/A"))
            ):

                st.write(
                    "**Impact explanation:**",
                    impact.get("explanation", "N/A")
                )

                st.write(
                    "**Recommended action:**",
                    impact.get("recommended_action", "N/A")
                )

    else:

        st.warning("No existing supplier impact data available.")

    st.divider()

    st.subheader("Uploaded Tender Supplier Impact")

    impacts = get_uploaded_impacts()

    if impacts:

        for item in impacts:

            st.write("**Field:**", item.get("field", "N/A"))

            st.metric(
                "Impact Level",
                item.get("impact_level", "N/A")
            )

            st.write(
                "**Impact Explanation:**",
                item.get("supplier_impact", "N/A")
            )

            st.write(
                "**Recommended Action:**",
                item.get("recommended_action", "N/A")
            )

            st.write(
                "**Decision Status:**",
                item.get("decision_status", "N/A")
            )

    else:

        st.info("No uploaded supplier impact analysis available.")


    st.divider()

    st.title("Supplier Digital Twin")
    st.caption(
        "Evaluate supplier capabilities against tender requirements."
    )

    if not has_permission(USER_ID, "supplier_digital_twin"):
        st.info(
            "Supplier Digital Twin demo data is restricted. "
            "Upload-based supplier evaluation will be available "
            "with your own tender workspace."
        )
        st.stop()

    require_permission(USER_ID, "supplier_digital_twin")

    tender_options = [
        f"TENDER_{number:03d}"
        for number in range(1, 6)
    ]

    selected_tender = st.selectbox(
        "Select Tender",
        tender_options,
        key="digital_twin_tender"
    )

    uploaded_profile = st.file_uploader(
        "Upload Supplier Profile (JSON)",
        type=["json"],
        key="supplier_profile_upload"
    )

    uploaded_evidence = st.file_uploader(
        "Upload Supplier Supporting Documents",
        type=["pdf", "png", "jpg", "jpeg", "xlsx", "docx"],
        accept_multiple_files=True,
        key="supplier_evidence_upload"
    )

    evidence_expiry_date = st.date_input(
    "Evidence Expiry Date",
    value=None,
    key="supplier_evidence_expiry_date"
)

    if uploaded_profile is not None:
        st.info("Uploaded supplier profile selected. Verification is required.")
    else:
        st.info("Currently using the sample supplier profile. Results are indicative.")

        # ============================================================
    # USER-SPECIFIC DIGITAL TWIN SESSION CACHE
    # ============================================================

    cache_owner = st.session_state.get(
        "digital_twin_cache_owner"
    )

    if cache_owner != USER_ID:

        for key in [
            "digital_twin_evaluation",
            "digital_twin_tender_impact",
            "digital_twin_supplier_profile",
            "digital_twin_improvements",
            "digital_twin_selected_tender"
        ]:
            st.session_state.pop(key, None)

        st.session_state["digital_twin_cache_owner"] = USER_ID

    if st.button("Evaluate Supplier Readiness"):
        try:
            if uploaded_profile is not None:
                supplier_profile = json.load(uploaded_profile)

                validation = validate_supplier_profile(supplier_profile)

                if not validation["valid"]:
                    st.error(
                        "Invalid supplier profile. Missing sections: "
                        + ", ".join(validation["missing_sections"])
                    )
                    st.stop()
            else:
                profile_path = (
                    BASE_DIR
                    / "data"
                    / "supplier_profiles"
                    / "sample_supplier.json"
                )

                supplier_profile = load_supplier_profile(profile_path)

            supplier_name = supplier_profile.get(
                "supplier", {}
            ).get("company_name", "unknown_supplier")

            saved_profile = load_supplier_profile_record(
                supplier_name,
                user_id=USER_ID
            )
            if saved_profile:
                supplier_profile["evidence"] = saved_profile.get(
                    "evidence",
                    supplier_profile.get("evidence", {})
                )

            if uploaded_evidence:
                supplier_name = supplier_profile.get(
                    "supplier", {}
                ).get("company_name", "unknown_supplier")

                saved_files = save_uploaded_evidence(
                    uploaded_evidence,
                    supplier_name,
                    user_id=USER_ID
                )

                for evidence_document in saved_files:
                    evidence_document["expiry_date"] = (
                        evidence_expiry_date.isoformat()
                        if evidence_expiry_date
                        else None
                    )

                update_evidence_tracking(
                    supplier_profile,
                    saved_files
                )

                st.success(
                    f"{len(saved_files)} evidence file(s) uploaded."
                )

                st.info(
                    "Evidence verification status: PENDING. "
                    "Manual verification is still required."
                )

            tender_requirements = load_tender_requirements(
                selected_tender
            )

            tender_impact_report = next(
                (
                    report for report in reports
                    if report.get("tender_id") == selected_tender
                    ),
                {}
            )

            evaluation = evaluate_supplier_for_tender(
                supplier_profile,
                tender_requirements
            )
            supplier_specific_impact = calculate_supplier_specific_impact(
                evaluation
            )
            improvement_report = generate_supplier_improvements(
                evaluation
            )

            st.session_state["digital_twin_evaluation"] = evaluation
            st.session_state["digital_twin_tender_impact"] = tender_impact_report
            st.session_state["digital_twin_supplier_profile"] = supplier_profile
            st.session_state["digital_twin_improvements"] = improvement_report

        except Exception as error:
            st.error(f"Evaluation failed: {error}")

    if st.session_state.get("digital_twin_selected_tender") != selected_tender:
        st.session_state["digital_twin_selected_tender"] = selected_tender
        st.session_state.pop("digital_twin_evaluation", None)
        st.session_state.pop("digital_twin_improvements", None)
        st.session_state.pop("digital_twin_tender_impact", None)

    evaluation = st.session_state.get("digital_twin_evaluation")
    improvement_report = st.session_state.get(
        "digital_twin_improvements"
    )

    if evaluation and improvement_report:
        tender_impact_report = st.session_state.get(
            "digital_twin_tender_impact", {}
        )

    st.subheader("Tender Impact Assessment")

    if evaluation and improvement_report:

        if st.session_state.get("digital_twin_selected_tender") != selected_tender:
            st.session_state["digital_twin_selected_tender"] = selected_tender
            st.session_state.pop("digital_twin_evaluation", None)
            st.session_state.pop("digital_twin_improvements", None)
            st.session_state.pop("digital_twin_tender_impact", None)

        tender_impact_report = st.session_state.get(
            "digital_twin_tender_impact", {}
        )

        st.subheader("Tender Impact Assessment")

        if tender_impact_report:
            impact = tender_impact_report.get("supplier_impact", {})
            direction = tender_impact_report.get("change_direction", {})
            verification = tender_impact_report.get("verification", {})

            col1, col2 = st.columns(2)

            col1.metric(
                "Tender Impact Level",
                impact.get("impact_level", "NOT AVAILABLE")
            )

            col2.metric(
                "Change Direction",
                direction.get("direction", "NOT AVAILABLE")
            )

            st.write(
                "**Impact Explanation:**",
                impact.get("explanation", "Not available")
            )

            st.write(
                "**Recommended Action:**",
                impact.get("recommended_action", "Not available")
            )

            st.write(
                "**Verification Status:**",
                verification.get("review_status", "NOT AVAILABLE")
            )

            st.caption(
                "Preliminary tender-level impact assessment. "
                "This is not an individualized supplier impact score."
            )
        else:
            st.warning(
                "No AI impact report is available for the selected tender."
            )

        st.subheader("Supplier Readiness")

        readiness = evaluation["readiness"]

        col1, col2, col3 = st.columns(3)

        col1.metric(
            "Readiness Score",
            (
                f"{readiness['readiness_score']}%"
                if readiness["readiness_score"] is not None
                else "Not assessed"
            )
        )

        col2.metric(
            "Readiness Level",
            readiness["readiness_level"]
        )

        col3.metric(
            "Assessment Coverage",
            f"{readiness['assessment_coverage']}%"
        )


        st.subheader("Supplier-Specific Impact Assessment")

        impact = supplier_specific_impact

        st.metric(
            "Supplier Impact Level",
            impact["impact_level"]
        )

        col1, col2, col3 = st.columns(3)

        col1.metric(
            "Capability Gaps",
            impact["capability_gaps"]
        )

        col2.metric(
            "Insufficient Information",
            impact["insufficient_information"]
        )

        col3.metric(
            "Rejected Evidence",
            impact["rejected_evidence_count"]
        )

        st.write("**Impact Reasons:**")

        if impact["reasons"]:
            for reason in impact["reasons"]:
                st.write(f"- {reason}")
        else:
            st.write("No supplier-specific impact issues detected.")

        st.caption(impact["notice"])


        st.subheader("Requirement Assessment")

        summary = evaluation["summary"]

        col1, col2, col3 = st.columns(3)

        col1.metric("MATCH", summary["match"])
        col2.metric("GAP", summary["gap"])
        col3.metric("INSUFFICIENT DATA", summary["insufficient_data"])

        st.subheader("EMD Assessment")

        emd_results = evaluation.get("category_results", {}).get("emd", [])

        if emd_results:
            for item in emd_results:
                st.write("**Requirement:**", item.get("requirement"))
                st.write("**Required EMD Amount:**", item.get("required_emd_amount"))
                st.write("**Status:**", item.get("status"))
                st.write("**Reason:**", item.get("reason"))
                st.divider()
        else:
            st.info("No EMD requirement found for this tender.")



        st.subheader("Supplier Evidence Documents")

        evidence_summary = evaluation.get("evidence_summary", {})

        st.write(
            "Verification Status:",
            evidence_summary.get("verification_status", "PENDING")
        )

        pending_documents = evidence_summary.get(
            "pending_documents", []
        )

        verified_documents = evidence_summary.get(
            "verified_documents", []
        )

        rejected_documents = evidence_summary.get(
            "rejected_documents", []
        )

        total_evidence = (
            len(pending_documents)
            + len(verified_documents)
            + len(rejected_documents)
        )

        verified_count = len(verified_documents)
        pending_count = len(pending_documents)
        rejected_count = len(rejected_documents)

        verification_percentage = (
            (verified_count / total_evidence) * 100
            if total_evidence > 0
            else 0
        )

        st.subheader("Evidence Verification Dashboard")

        col1, col2, col3, col4 = st.columns(4)

        col1.metric("Total Evidence", total_evidence)
        col2.metric("Pending", pending_count)
        col3.metric("Verified", verified_count)
        col4.metric("Rejected", rejected_count)

        st.write(
            "Verification Completion:",
            f"{verification_percentage:.2f}%"
        )

        st.progress(verification_percentage / 100)


        st.subheader("Evidence Integrity Summary")



        all_evidence_documents = (
            pending_documents
            + verified_documents
            + rejected_documents
        )



        integrity_results = [
            verify_evidence_integrity(
                document,
                user_id=USER_ID
            )
            for document in all_evidence_documents
        ]

        integrity_counts = {
            "INTEGRITY_OK": integrity_results.count("INTEGRITY_OK"),
            "INTEGRITY_FAILED": integrity_results.count("INTEGRITY_FAILED"),
            "FILE_NOT_FOUND": integrity_results.count("FILE_NOT_FOUND"),
            "HASH_NOT_AVAILABLE": integrity_results.count("HASH_NOT_AVAILABLE")
        }

        col1, col2, col3, col4 = st.columns(4)

        col1.metric("Integrity Passed", integrity_counts["INTEGRITY_OK"])
        col2.metric("Integrity Failed", integrity_counts["INTEGRITY_FAILED"])
        col3.metric("File Missing", integrity_counts["FILE_NOT_FOUND"])
        col4.metric("Hash Unavailable", integrity_counts["HASH_NOT_AVAILABLE"])



        st.subheader("Evidence Expiry Alerts Dashboard")

        all_evidence_documents = (
            pending_documents
            + verified_documents
            + rejected_documents
        )

        expired_documents = []
        expiring_soon_documents = []
        valid_documents = []
        renewal_required_documents = []

        for document in all_evidence_documents:
            if not isinstance(document, dict):
                continue

            expiry_status = check_evidence_expiry(document)

            renewal_status = check_evidence_renewal(document)

            if renewal_status == "RENEWAL_REQUIRED":
                renewal_required_documents.append(document)

            if expiry_status == "EXPIRED":
                expired_documents.append(document)

            elif expiry_status == "EXPIRING_SOON":
                expiring_soon_documents.append(document)

            elif expiry_status == "VALID":
                valid_documents.append(document)

        expiry_col1, expiry_col2, expiry_col3, expiry_col4 = st.columns(4)

        expiry_col1.metric(
            "Expired",
            len(expired_documents)
        )

        expiry_col2.metric(
            "Expiring Soon",
            len(expiring_soon_documents)
        )

        expiry_col3.metric(
            "Valid",
            len(valid_documents)
        )

        expiry_col4.metric(
            "Renewal Required",
            len(renewal_required_documents)
        )

        with st.expander("View Expired Documents"):
            if expired_documents:
                for document in expired_documents:
                    st.error(document.get("filename", "Unknown"))
            else:
                st.success("No expired documents.")

        with st.expander("View Renewal Required Documents"):
            if renewal_required_documents:
                for document in renewal_required_documents:
                    st.warning(
                        document.get("filename", "Unknown")
                    )
            else:
                st.success("No documents require renewal.")

        with st.expander("View Expiring Soon Documents"):
            if expiring_soon_documents:
                for document in expiring_soon_documents:
                    st.warning(document.get("filename", "Unknown"))
            else:
                st.success("No documents expiring soon.")

        with st.expander("View Valid Documents"):
            if valid_documents:
                for document in valid_documents:
                    st.success(document.get("filename", "Unknown"))
            else:
                st.info("No valid documents.")

                st.subheader("Renew Evidence Document")

        supplier_profile = st.session_state.get(
            "digital_twin_supplier_profile", {}
        )

        supplier_name = supplier_profile.get(
            "supplier", {}
        ).get("company_name", "Unknown Supplier")

        renewal_options = [
            document.get("filename")
            for document in all_evidence_documents
            if isinstance(document, dict) and document.get("filename")
        ]

        if renewal_options:
            previous_filename = st.selectbox(
                "Select Previous Evidence Document",
                renewal_options,
                key="renewal_previous_document"
            )

            renewal_file = st.file_uploader(
                "Upload Replacement Evidence Document",
                type=["pdf", "png", "jpg", "jpeg", "xlsx", "docx"],
                key="renewal_replacement_upload"
            )

            renewal_expiry_date = st.date_input(
                "Replacement Document Expiry Date",
                value=None,
                key="renewal_expiry_date"
            )

            if st.button("Submit Evidence Renewal"):
                if renewal_file is None:
                    st.error("Please upload a replacement document.")
                else:
                    saved_renewal_files = save_uploaded_evidence(
                        [renewal_file],
                        supplier_name,
                        user_id=USER_ID
                    )
                    if saved_renewal_files:
                        replacement_document = saved_renewal_files[0]


                        replacement_document["expiry_date"] = (
                            renewal_expiry_date.isoformat()
                            if renewal_expiry_date
                            else None
                        )

                        supplier_profile = record_evidence_renewal(
                            supplier_profile,
                            previous_filename,
                            replacement_document,
                            user_id=USER_ID
                        )

                        save_supplier_profile_record(
                            supplier_profile,
                            user_id=USER_ID
                        )

                        st.session_state[
                            "digital_twin_supplier_profile"
                        ] = supplier_profile

                        st.success(
                            "Evidence renewal recorded successfully."
                        )
                    else:
                        st.error(
                            "Replacement upload was not saved. "
                            "Check whether this file already exists."
                        )
        else:
            st.info("No previous evidence documents available for renewal.")

        st.subheader("Evidence Renewal History")

        renewal_history = supplier_profile.get(
            "evidence", {}
        ).get("renewal_history", [])

        with st.expander("View Renewal History"):
            if renewal_history:
                for record in renewal_history:
                    st.write(
                        "**Previous Document:**",
                        record.get("filename", "Unknown")
                    )

                    st.write(
                        "**Replacement Document:**",
                        record.get("renewed_by", "Unknown")
                    )

                    st.write(
                        "**Replacement SHA-256 Hash:**",
                        record.get("replacement_sha256", "Not available")
                    )

                    replacement_integrity_document = {
                        "path": record.get("replacement_path", ""),
                        "sha256": record.get("replacement_sha256", "")
                    }

                    replacement_integrity = verify_evidence_integrity(
                        replacement_integrity_document,
                        user_id=USER_ID
                    )

                    if replacement_integrity == "INTEGRITY_OK":
                        st.success("Replacement Integrity: VERIFIED")
                    elif replacement_integrity == "INTEGRITY_FAILED":
                        st.error("Replacement Integrity: FAILED")
                    else:
                        st.warning(
                            f"Replacement Integrity: {replacement_integrity}"
                        )

                    renewed_at = record.get("renewed_at", "Unknown")

                    if renewed_at != "Unknown":
                        renewed_at = datetime.fromisoformat(
                            renewed_at
                        ).astimezone().strftime("%d-%m-%Y, %I:%M %p")

                    st.write(
                        "**Renewed At:**",
                        renewed_at
                    )

                    st.divider()
            else:
                st.info("No renewal history available.")

        st.subheader("Download Evidence Report")

        if st.button("Generate Evidence PDF Report"):

            report_buffer = BytesIO()

            doc = SimpleDocTemplate(
                report_buffer,
                pagesize=A4
            )

            styles = getSampleStyleSheet()
            story = []

            supplier_profile = st.session_state.get(
                "digital_twin_supplier_profile", {}
            )

            supplier_name = supplier_profile.get(
                "supplier", {}
            ).get("company_name", "Unknown Supplier")

            story.append(
                Paragraph(
                    "TENDER AI - Evidence Verification Report",
                    styles["Title"]
                )
            )

            story.append(Spacer(1, 15))

            story.append(
                Paragraph(
                    f"Supplier Name: {escape(str(supplier_name))}",
                    styles["Normal"]
                )
            )

            story.append(Spacer(1, 15))

            report_data = [
                ["Metric", "Count"],
                ["Total Evidence", str(total_evidence)],
                ["Pending", str(pending_count)],
                ["Verified", str(verified_count)],
                ["Rejected", str(rejected_count)],
                ["Verification Completion", f"{verification_percentage:.2f}%"]
            ]

            report_table = Table(report_data)

            report_table.setStyle(
                TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightblue),
                    ("GRID", (0, 0), (-1, -1), 1, colors.black),
                    ("PADDING", (0, 0), (-1, -1), 8),
                ])
            )

            story.append(report_table)
            story.append(Spacer(1, 20))

            story.append(
                Paragraph(
                    "Individual Evidence Records",
                    styles["Heading2"]
                )
            )

            document_data = [
    [
        "Filename",
        "Decision",
        "Reviewed At (UTC)",
        "Expiry Date",
        "Expiry Status",
        "SHA-256 Hash",
        "Integrity",
        "Reviewer Notes"
    ]
]

            all_documents = (
                [(doc, "PENDING") for doc in pending_documents]
                + [(doc, "VERIFIED") for doc in verified_documents]
                + [(doc, "REJECTED") for doc in rejected_documents]
            )

            for document, decision in all_documents:

                integrity_status = verify_evidence_integrity(
                    document,
                    user_id=USER_ID
                )

                expiry_status = check_evidence_expiry(document)
                expiry_date_display = document.get(
                    "expiry_date", "Not available"
                    )

                stored_hash = str(document.get("sha256", "Not available"))

                hash_display = "<br/>".join(
                    stored_hash[i:i + 16]
                    for i in range(0, len(stored_hash), 16)
                )

                document_data.append([
                    Paragraph(
                        escape(str(document.get("filename", "Unknown"))),
                        styles["Normal"]
                    ),
                    decision,
                    expiry_date_display,
                    expiry_status,
                    Paragraph(
                        escape(str(document.get("reviewed_at", "Not reviewed"))),
                        styles["Normal"]
                    ),
                    Paragraph(hash_display, styles["Normal"]),
                    integrity_status,
                    Paragraph(
                        escape(str(document.get("reviewer_notes", "No notes"))),
                        styles["Normal"]
                    )
                ])

            document_table = Table(
                document_data,
                repeatRows=1,
                colWidths=[
                    25 * mm,
                    16 * mm,
                    25 * mm,
                    20 * mm,
                    23 * mm,
                    28 * mm,
                    18 * mm,
                    15 * mm
                ]
            )

            document_table.setStyle(
                TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightblue),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("FONTSIZE", (0, 0), (-1, -1), 7),
                    ("PADDING", (0, 0), (-1, -1), 5),
                ])
            )

            story.append(document_table)
            story.append(Spacer(1, 20))

            doc.build(story)

            st.download_button(
                label="Download Evidence PDF",
                data=report_buffer.getvalue(),
                file_name="TENDER_AI_Evidence_Report.pdf",
                mime="application/pdf"
            )

        st.write("Pending Documents:", len(pending_documents))
        st.write("Verified Documents:", len(verified_documents))
        st.write("Rejected Documents:", len(rejected_documents))

        st.subheader("Evidence Audit Trail")

        for document in verified_documents:
            if isinstance(document, dict):
                st.write("Decision: VERIFIED")
                st.write("Document:", document.get("filename", "Unknown"))
                st.write(
                    "Reviewed At (UTC):",
                    document.get("reviewed_at", "Not recorded")
                )
                st.write(
                    "Reviewer Notes:",
                    document.get("reviewer_notes", "No notes")
                )
                st.divider()

        for document in rejected_documents:
            if isinstance(document, dict):
                st.write("Decision: REJECTED")
                st.write("Document:", document.get("filename", "Unknown"))
                st.write(
                    "Reviewed At (UTC):",
                    document.get("reviewed_at", "Not recorded")
                )
                st.write(
                    "Reviewer Notes:",
                    document.get("reviewer_notes", "No notes")
                )
                st.divider()

        if pending_documents:
            st.write("**Manual Evidence Review**")

            supplier_profile = st.session_state.get(
                "digital_twin_supplier_profile", {}
            )

            for index, document in enumerate(pending_documents):
                if isinstance(document, dict):
                    filename = document.get(
                        "filename", "Unknown file"
                    )

                    st.write(f"Review: {filename}")

                    integrity_status = verify_evidence_integrity(
                        document,
                        user_id=USER_ID
                    )

                    evidence_path = (
                        resolve_user_evidence_file(document, USER_ID)
                        if integrity_status == "INTEGRITY_OK"
                        else None
                    )

                    expiry_status = check_evidence_expiry(document)

                    if expiry_status == "EXPIRED":
                        st.error("Evidence Expiry: Document has expired.")

                    elif expiry_status == "EXPIRING_SOON":
                        st.warning("Evidence Expiry: Expires within 30 days.")

                    elif expiry_status == "VALID":
                        st.success("Evidence Expiry: Valid.")

                    elif expiry_status == "INVALID_EXPIRY_DATE":
                        st.warning("Evidence Expiry: Invalid expiry date.")

                    else:
                        st.info("Evidence Expiry: Expiry date not available.")

                    if integrity_status == "INTEGRITY_OK":
                        st.success("Evidence Integrity: Verified")

                    elif integrity_status == "INTEGRITY_FAILED":
                        st.error("Evidence Integrity: File has been modified!")

                    elif integrity_status == "FILE_NOT_FOUND":
                        st.error("Evidence Integrity: File not found.")

                    else:
                        st.warning("Evidence Integrity: SHA-256 hash unavailable.")

                    if evidence_path is not None and evidence_path.exists():
                        with open(evidence_path, "rb") as evidence_file:
                            st.download_button(
                                label="Download Evidence",
                                data=evidence_file.read(),
                                file_name=filename,
                                key=f"download_evidence_{filename}"
                            )

                        if evidence_path.suffix.lower() == ".pdf":
                            pdf_bytes = evidence_path.read_bytes()

                            pdf_base64 = base64.b64encode(
                                pdf_bytes
                            ).decode("utf-8")

                            st.markdown(
                                f"""
                                <iframe
                                    src="data:application/pdf;base64,{pdf_base64}"
                                    width="100%"
                                    height="600"
                                    type="application/pdf">
                                </iframe>
                                """,
                                unsafe_allow_html=True
                            )

                        elif evidence_path.suffix.lower() in [
                            ".png",
                            ".jpg",
                            ".jpeg"
                        ]:
                            st.image(
                                str(evidence_path),
                                caption=filename,
                                width="stretch"
                            )

                        else:
                            st.info(
                                "Preview is available for PDF, PNG, "
                                "and JPG files only."
                            )
                    else:
                        st.warning("Evidence file not found.")

                    reviewer_notes = st.text_input(
                        "Reviewer Notes",
                        key=f"evidence_notes_{index}"
                    )

                    col1, col2 = st.columns(2)

                    if col1.button(
                        "Mark Verified",
                        key=f"verify_{index}"
                    ):
                        verify_evidence_document(
                            supplier_profile,
                            filename,
                            "VERIFIED",
                            reviewer_notes,
                            user_id=USER_ID
                        )

                        evaluation["evidence_summary"] = (
                            supplier_profile["evidence"]
                        )

                        st.session_state[
                            "digital_twin_supplier_profile"
                        ] = supplier_profile

                        save_supplier_profile_record(
                            supplier_profile,
                            user_id=USER_ID
                        )

                        st.session_state[
                            "digital_twin_evaluation"
                        ] = evaluation

                        st.rerun()

                    if col2.button(
                        "Reject",
                        key=f"reject_{index}"
                    ):
                        verify_evidence_document(
                            supplier_profile,
                            filename,
                            "REJECTED",
                            reviewer_notes,
                            user_id=USER_ID
                        )

                        evaluation["evidence_summary"] = (
                            supplier_profile["evidence"]
                        )

                        st.session_state[
                            "digital_twin_supplier_profile"
                        ] = supplier_profile

                        save_supplier_profile_record(
                            supplier_profile,
                            user_id=USER_ID
                        )

                        st.session_state[
                            "digital_twin_evaluation"
                        ] = evaluation

                        st.rerun()

        if pending_documents:
            st.write("**Pending Evidence Files**")

            for document in pending_documents:
                if isinstance(document, dict):
                    st.write(
                        f"**Document:** {document.get('filename', 'Unknown file')}"
                    )

                    if document.get("replaces"):
                        st.write(
                            "**Submission Type:** Replacement Document"
                        )
                        st.write(
                            "**Replaces:**",
                            document.get("replaces")
                        )
                    else:
                        st.write("**Submission Type:** New Document")
                    st.write("**Status:** PENDING")
                    st.divider()

        if verified_documents:
            st.write("**Verified Evidence Files**")

            for document in verified_documents:
                if isinstance(document, dict):

                    st.write(
                        "**Document:**",
                        document.get("filename", "Unknown file")
                    )
                    st.success("Status: VERIFIED")

                    st.write(
                        "**Reviewed At (UTC):**",
                        document.get("reviewed_at", "Not available")
                    )

                    st.write(
                        "**Reviewer Notes:**",
                        document.get("reviewer_notes", "No notes provided")
                    )

                    st.divider()


        if rejected_documents:
            st.write("**Rejected Evidence Files**")

            for document in rejected_documents:
                if isinstance(document, dict):

                    st.write(
                        "**Document:**",
                        document.get("filename", "Unknown file")
                    )

                    st.error("Status: REJECTED")

                    st.write(
                        "**Reviewed At (UTC):**",
                        document.get("reviewed_at", "Not available")
                    )

                    st.write(
                        "**Reviewer Notes:**",
                        document.get("reviewer_notes", "No notes provided")
                    )

                    st.divider()

        st.subheader("Supplier Improvement Recommendations")

        st.write(
            "Total Recommendations:",
            improvement_report["total_recommendations"]
        )

        for index, item in enumerate(
            improvement_report["recommendations"],
            start=1
        ):

            with st.expander(
                f"{index}. {item['category'].title()} - "
                f"{item['status']}"
            ):

                st.write("**Requirement:**", item["requirement"])
                st.write("**Priority:**", item["priority"])
                st.write("**Action Type:**", item["action_type"])
                st.write(
                    "**Recommended Action:**",
                    item["recommended_action"]
                )
                st.write(
                    "**Evidence Status:**",
                    item["evidence_verification_status"]
                )

        st.caption(improvement_report["notice"])



# ============================================================
# PAGE 5 — AI INTELLIGENCE DASHBOARD (PHASE 3)
# ============================================================

elif page == "AI Intelligence Dashboard":

    try:
        require_permission(USER_ID, "ai_intelligence_reports")
    except PermissionError as auth_error:
        st.error(f"Access denied: {auth_error}")
        st.stop()

    st.title("AI Intelligence Dashboard")
    st.caption(
        "ASHMORA Phase-3 — Risk Scoring, Predictive Baseline Indicators, "
        "Explainable AI (XAI), and Evidence-Backed Recommendations."
    )

    try:
        import plotly.graph_objects as go
        has_plotly = True
    except ImportError:
        go = None
        has_plotly = False

    def _render_phase3_bundle(bundle, *, heading):
        risk = bundle["risk_assessment"]
        insights = bundle["predictive_insights"]
        impact = bundle["supplier_impact"]
        recommendations = bundle["recommendations"]
        xai = bundle["xai"]
        meta = bundle["prediction_metadata"]

        st.subheader(heading)

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Overall Risk Score", f"{risk['overall_risk_score']} / 100")
        c2.metric("Risk Category", risk["risk_category"])
        c3.metric("Compliance Readiness", impact["compliance_readiness"].replace("_", " "))
        c4.metric("Critical / Total Factors", f"{sum(1 for f in risk['risk_factors'] if f['severity'] == 'CRITICAL')} / {risk['total_risk_factors']}")

        if has_plotly:
            gauge_col, bar_col = st.columns(2)
            with gauge_col:
                fig_gauge = go.Figure(
                    go.Indicator(
                        mode="gauge+number",
                        value=risk["overall_risk_score"],
                        title={"text": "Tender Risk Score (0-100)", "font": {"color": "#EAF4FF"}},
                        gauge={
                            "axis": {"range": [0, 100], "tickcolor": "#A9C3D7"},
                            "bar": {"color": "#55D8F0"},
                            "bgcolor": "#0D1A2B",
                            "steps": [
                                {"range": [0, 25], "color": "#133A3A"},
                                {"range": [25, 50], "color": "#263B59"},
                                {"range": [50, 75], "color": "#5A3F1A"},
                                {"range": [75, 100], "color": "#5A1F28"},
                            ],
                        },
                    )
                )
                fig_gauge.update_layout(
                    paper_bgcolor="#081321",
                    font={"color": "#EAF4FF"},
                    height=280,
                    margin=dict(l=20, r=20, t=50, b=20),
                )
                st.plotly_chart(fig_gauge, width="stretch")

            with bar_col:
                breakdown = risk.get("category_breakdown", {})
                if breakdown:
                    fig_bar = go.Figure(
                        go.Bar(
                            x=list(breakdown.values()),
                            y=list(breakdown.keys()),
                            orientation="h",
                            marker_color="#55D8F0",
                        )
                    )
                    fig_bar.update_layout(
                        title="XAI Score Contributions by Risk Domain",
                        paper_bgcolor="#081321",
                        plot_bgcolor="#0D1A2B",
                        font={"color": "#EAF4FF"},
                        height=280,
                        margin=dict(l=20, r=20, t=50, b=20),
                    )
                    st.plotly_chart(fig_bar, width="stretch")
                else:
                    st.info("No risk domain contributions detected for this report.")
        else:
            st.progress(min(1.0, max(0.0, risk["overall_risk_score"] / 100.0)))
            breakdown = risk.get("category_breakdown", {})
            if breakdown:
                st.markdown("**Risk Category Score Contributions**")
                st.bar_chart(pd.Series(breakdown))

        st.divider()
        st.markdown("**Predictive Baseline Insights**")
        p1, p2, p3, p4, p5 = st.columns(5)
        p1.metric("Deadline Sensitivity", insights["deadline_sensitivity"]["level"])
        p2.metric("Eligibility Impact", insights["supplier_eligibility_impact"]["level"])
        p3.metric("Complexity", insights["requirement_complexity"]["level"])
        p4.metric("Change Severity", insights["change_severity"]["level"])
        p5.metric("Compliance Difficulty", insights["compliance_difficulty"]["level"])

        sufficiency = insights["data_sufficiency"]
        st.info(
            f"Mode: **{insights['analysis_mode']}** | "
            f"Model Version: **{meta['model_version']}** | "
            f"ML Data Sufficiency: **{'Sufficient' if sufficiency['sufficient_for_ml'] else 'Insufficient'}** — "
            f"{sufficiency['reason']}"
        )

        st.divider()
        st.markdown("**Supplier Impact Summary**")
        sc = impact["summary_counts"]
        s1, s2, s3, s4, s5 = st.columns(5)
        s1.metric("Eligibility Changes", sc["eligibility_changes"])
        s2.metric("Financial Risks", sc["financial_qualification_risks"])
        s3.metric("Technical Risks", sc["technical_compliance_risks"])
        s4.metric("Documentation Gaps", sc["documentation_gaps"])
        s5.metric("Disqualification Risks", sc["potential_disqualification_factors"])

        st.divider()
        st.markdown("**Critical & Detected Risk Factors (Explainable AI)**")
        factors = xai["factor_explanations"]
        if factors:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Factor ID": f["factor_id"],
                            "Severity": f["severity"],
                            "Points": f["score_contribution"],
                            "What Detected": f["what_detected"],
                            "Why Detected": f["why_detected"],
                            "Source Clause": f["supporting_clause"],
                            "Next Action": f["next_action"],
                        }
                        for f in factors
                    ]
                ),
                width="stretch",
                hide_index=True,
            )
        else:
            st.success("No evidence-backed risk factors were detected in this report.")

        st.divider()
        st.markdown("**Evidence-Backed Recommendations**")
        if recommendations:
            for rec in recommendations:
                with st.expander(f"[{rec['priority']}] {rec['title']} ({rec['related_tender']})"):
                    st.write("**Reason:**", rec["reason"])
                    st.write("**Suggested Action:**", rec["suggested_action"])
                    st.write("**Related Clause:**", rec["related_clause"])
                    st.caption("Preliminary decision support — verify official tender documents.")
        else:
            st.info("No corrective actions are currently triggered by the available evidence.")

        st.warning(xai["prediction_vs_fact_notice"])

    user_phase5 = load_user_phase5_intelligence(USER_ID, actor_user_id=USER_ID)
    if user_phase5 is not None:
        _render_phase3_bundle(
            user_phase5,
            heading="My Uploaded Tender Intelligence",
        )
        st.divider()
        st.markdown("**Phase-5 Predictive Risk & Eligibility Summary**")
        elig = user_phase5["eligibility_prediction"]
        fin = user_phase5["financial_intelligence"]
        dl = user_phase5["deadline_intelligence"]
        alerts = user_phase5["alerts"]

        e1, e2, e3, e4 = st.columns(4)
        e1.metric("Eligibility Prediction", elig["eligibility_status"].replace("_", " "))
        e2.metric("Financial Risk Level", fin["financial_risk_level"])
        e3.metric("Deadline Pressure", dl["compliance_pressure_indicator"])
        e4.metric("Active Risk Alerts", len(alerts))

        if alerts:
            with st.expander(f"Intelligent Risk Alerts ({len(alerts)})"):
                for a in alerts:
                    st.warning(
                        f"**[{a['severity']}] {a['risk_category']}** — "
                        f"{a['supporting_evidence']} | Action: {a['recommended_action']}"
                    )

        st.caption(dl["official_deadline_notice"])
    else:
        user_phase3 = load_user_phase3_intelligence(USER_ID, actor_user_id=USER_ID)
        if user_phase3 is not None:
            _render_phase3_bundle(
                user_phase3,
                heading="My Uploaded Tender Intelligence",
            )
        else:
            st.info(
                "Upload and analyze an original tender and corrigendum in 'Upload & Compare' "
                "to generate your personalized AI Intelligence Dashboard."
            )

    if has_permission(USER_ID, "supplier_digital_twin"):
        st.divider()
        st.subheader("Administrator: Shared Demonstration Tenders Risk Overview")
        demo_p5 = load_admin_demo_phase5_intelligence(USER_ID, base_dir=BASE_DIR)
        demo_bundles = demo_p5["tenders"]
        hist = demo_p5["historical_analysis"]
        ml_info = demo_p5["ml_readiness"]

        if demo_bundles:
            overview_rows = [
                {
                    "Tender ID": b["tender_id"],
                    "Risk Score": b["risk_assessment"]["overall_risk_score"],
                    "Risk Category": b["risk_assessment"]["risk_category"],
                    "Eligibility": b["eligibility_prediction"]["eligibility_status"],
                    "Financial Risk": b["financial_intelligence"]["financial_risk_level"],
                    "Deadline Pressure": b["deadline_intelligence"]["compliance_pressure_indicator"],
                    "Alerts": len(b["alerts"]),
                }
                for b in demo_bundles
            ]
            st.dataframe(
                pd.DataFrame(overview_rows),
                width="stretch",
                hide_index=True,
            )
            st.info(
                f"Historical Analysis: **{hist['tenders_analyzed']}** tender(s) "
                f"(`{hist['status']}`) | ML Training Enabled: **{ml_info['ml_training_enabled']}** — "
                f"{ml_info.get('reason', 'Evaluated.')}"
            )
            if has_plotly:
                fig_dist = go.Figure(
                    go.Bar(
                        x=[r["Tender ID"] for r in overview_rows],
                        y=[r["Risk Score"] for r in overview_rows],
                        marker_color="#63E3C2",
                    )
                )
                fig_dist.update_layout(
                    title="Demonstration Tenders — Risk Score Distribution",
                    paper_bgcolor="#081321",
                    plot_bgcolor="#0D1A2B",
                    font={"color": "#EAF4FF"},
                    yaxis={"range": [0, 100]},
                    height=260,
                    margin=dict(l=20, r=20, t=50, b=20),
                )
                st.plotly_chart(fig_dist, width="stretch")
        else:
            st.info("No shared demonstration tender reports available.")


# ============================================================
# PAGE 5 — AI INTELLIGENCE REPORTS
# ============================================================

elif page == "AI Intelligence Reports":

    st.title("AI Intelligence Reports")

    # --------------------------------------------------------
    # EXISTING TENDER REPORTS
    # --------------------------------------------------------

    st.subheader("Existing Tender Dataset")

    if reports:

        st.json(reports)

        json_data = json.dumps(
            reports,
            indent=4,
            ensure_ascii=False
        )

        st.download_button(
            "Download Existing JSON Report",
            data=json_data,
            file_name="tender_ai_report.json",
            mime="application/json"
        )

        csv_path = CHANGE_DIR / "ai_intelligence_report.csv"

        if csv_path.exists():

            st.download_button(
                "Download Existing CSV Report",
                data=csv_path.read_bytes(),
                file_name="tender_ai_report.csv",
                mime="text/csv"
            )

        # NEW: EXISTING PDF REPORT

        try:

            existing_pdf = generate_pdf_report(
                "TENDER AI - Existing Tender Analysis",
                reports
            )

            st.download_button(
                "Download Existing PDF Report",
                data=existing_pdf,
                file_name="tender_ai_existing_report.pdf",
                mime="application/pdf",
                type="primary"
            )

        except Exception as error:

            st.error(f"Could not generate existing PDF: {error}")

    else:

        st.warning("Existing AI reports are not available.")

    st.divider()

    # --------------------------------------------------------
    # UPLOADED TENDER REPORTS
    # --------------------------------------------------------

    st.subheader("Uploaded Tender Report")

    if uploaded_report:

        st.json(uploaded_report)

        uploaded_json = json.dumps(
            uploaded_report,
            indent=4,
            ensure_ascii=False
        )

        st.download_button(
            "Download Uploaded Tender JSON",
            data=uploaded_json,
            file_name="uploaded_tender_report.json",
            mime="application/json"
        )

        # EXISTING CSV DOWNLOADS (strictly scoped to user workspace)

        csv_download_dir = (
            UPLOAD_ANALYSIS_DIR
            if (is_admin and using_legacy_uploaded_report)
            else USER_ANALYSIS_DIR
        )

        for filename, label in [
            ("semantic_matches.csv", "Semantic Matches CSV"),
            ("field_comparison.csv", "Field Comparison CSV"),
            ("change_direction.csv", "Change Direction CSV"),
            ("supplier_impact.csv", "Supplier Impact CSV")
        ]:

            try:
                file_path = resolve_path_within(
                    csv_download_dir,
                    filename,
                    must_exist=False
                )
            except ValueError:
                continue

            if file_path.exists() and file_path.is_file():

                st.download_button(
                    f"Download {label}",
                    data=file_path.read_bytes(),
                    file_name=filename,
                    mime="text/csv",
                    key=f"download_{label}_{filename}"
                )

        # NEW: UPLOADED PDF REPORT

        try:

            uploaded_pdf = generate_pdf_report(
                "TENDER AI - Uploaded Tender Analysis",
                uploaded_report
            )

            st.download_button(
                "Download Uploaded Tender PDF Report",
                data=uploaded_pdf,
                file_name="tender_ai_uploaded_report.pdf",
                mime="application/pdf",
                type="primary"
            )

        except Exception as error:

            st.error(f"Could not generate uploaded PDF: {error}")

    else:

        st.info(
            "Run an uploaded tender analysis to generate its report."
        )

# ============================================================
# PAGE 6 — PREDICTIVE & EXPLAINABLE INTELLIGENCE
# ============================================================

elif page == "Predictive & Explainable Intelligence":

    try:
        require_permission(USER_ID, "supplier_digital_twin")
    except PermissionError as auth_error:
        st.error(f"Access denied: {auth_error}")
        st.stop()

    st.title("Predictive & Explainable Intelligence")

    st.caption(
        "Historical tender patterns, risk indicators and "
        "evidence-based explanations."
    )

    BASE_DIR = Path(__file__).resolve().parent

    predictive_path = (
        BASE_DIR / "data" / "processed"
        / "predictive_intelligence"
        / "predictive_tender_intelligence_report.json"
    )

    explainable_path = (
        BASE_DIR / "data" / "processed"
        / "explainable_intelligence"
        / "explainable_tender_intelligence_report.json"
    )

    if not predictive_path.exists():
        st.error("Predictive intelligence report is unavailable.")

    elif not explainable_path.exists():
        st.error("Explainable intelligence report is unavailable.")

    else:

        with open(predictive_path, "r", encoding="utf-8") as file:
            predictive_report = json.load(file)

        with open(explainable_path, "r", encoding="utf-8") as file:
            explainable_report = json.load(file)

        # ----------------------------------------------------
        # OVERALL INTELLIGENCE SUMMARY
        # ----------------------------------------------------

        st.subheader("Intelligence Overview")

        change_patterns = predictive_report.get(
            "historical_change_patterns", {}
        )

        supplier_patterns = predictive_report.get(
            "supplier_impact_patterns", {}
        )

        col1, col2, col3, col4 = st.columns(4)

        col1.metric(
            "Tenders Analyzed",
            predictive_report.get("dataset_scope", {}).get(
                "tenders_analyzed", 0
            )
        )

        col2.metric(
            "Supplier Recommendations",
            supplier_patterns.get("total_recommendations", 0)
        )

        col3.metric(
            "Manual Verification",
            change_patterns.get("manual_verification_count", 0)
        )

        col4.metric(
            "Total Explanations",
            sum(
                report.get("total_explanations", 0)
                for report in explainable_report.get(
                    "tender_reports", []
                )
            )
        )

        st.divider()

        # ----------------------------------------------------
        # HISTORICAL CHANGE PATTERNS
        # ----------------------------------------------------

        st.subheader("Historical Tender Change Patterns")

        direction_data = change_patterns.get(
            "direction_distribution", {}
        )

        if direction_data:
            st.bar_chart(direction_data)
        else:
            st.info("No historical change patterns available.")

                # Changed fields chart
        changed_fields = change_patterns.get(
            "changed_field_distribution", {}
        )

        if changed_fields:
            st.markdown("**Changed Fields Distribution**")
            st.bar_chart(changed_fields)

        # Supplier impact chart
        supplier_impact = change_patterns.get(
            "supplier_impact_distribution", {}
        )

        if supplier_impact:
            st.markdown("**Supplier Impact Distribution**")
            st.bar_chart(supplier_impact)

        st.divider()

        # ----------------------------------------------------
        # SUPPLIER IMPACT PATTERNS
        # ----------------------------------------------------

        st.subheader("Supplier Recommendation Analysis")

        col1, col2 = st.columns(2)

        with col1:
            st.markdown("**Priority Distribution**")
            priority_data = supplier_patterns.get(
                "priority_distribution", {}
            )

            if priority_data:
                st.bar_chart(priority_data)

        with col2:
            st.markdown("**Change Status Distribution**")
            status_data = supplier_patterns.get(
                "change_status_distribution", {}
            )

            if status_data:
                st.bar_chart(status_data)

        st.divider()

        # ----------------------------------------------------
        # TENDER-WISE INTELLIGENCE
        # ----------------------------------------------------

        st.subheader("Tender-wise Intelligence")

        tender_ids = [
            report.get("tender_id")
            for report in explainable_report.get("tender_reports", [])
            if report.get("tender_id")
        ]

        if tender_ids:

            selected_tender = st.selectbox(
                "Select Tender",
                tender_ids,
                key="predictive_explainable_tender"
            )

            predictive_tender = next(
                (
                    item for item in predictive_report.get(
                        "tender_intelligence_indicators", []
                    )
                    if item.get("tender_id") == selected_tender
                ),
                {}
            )

            explainable_tender = next(
                (
                    item for item in explainable_report.get(
                        "tender_reports", []
                    )
                    if item.get("tender_id") == selected_tender
                ),
                {}
            )

            st.markdown("**Tender Assessment Status**")
            st.write(predictive_tender.get("status", "N/A"))

            st.markdown("**Risk Summary**")
            st.json(predictive_tender.get("risk_summary", {}))

            st.markdown("**Impact Summary**")
            st.json(predictive_tender.get("impact_summary", {}))

            st.markdown("**Intelligence Indicators**")

            indicators = predictive_tender.get("indicators", [])

            if indicators:
                for indicator in indicators:
                    st.warning(
                        f"{indicator.get('indicator', 'N/A')}: "
                        f"{indicator.get('explanation', 'N/A')}"
                    )
            else:
                st.info("No indicators available.")

            st.divider()

            # ------------------------------------------------
            # EXPLAINABLE AI FINDINGS
            # ------------------------------------------------

            st.subheader("Explainable AI Findings")

            explanations = explainable_tender.get(
                "explanations", []
            )

            st.metric(
                "Explanations Generated",
                explainable_tender.get("total_explanations", 0)
            )

            for index, explanation in enumerate(explanations, start=1):

                explanation_type = explanation.get(
                    "explanation_type", "UNKNOWN"
                )

                with st.expander(
                    f"{index}. {explanation_type}"
                ):
                    st.json(explanation)

        else:
            st.warning("No tender explanation reports are available.")

        st.divider()

        # ----------------------------------------------------
        # INTELLIGENCE RECOMMENDATIONS
        # ----------------------------------------------------

        st.subheader("Intelligence Recommendations")

        recommendations = predictive_report.get(
            "intelligence_recommendations", []
        )

        for recommendation in recommendations:
            st.warning(
                f"**{recommendation.get('priority', 'N/A')}** — "
                f"{recommendation.get('recommendation', 'N/A')}"
            )
            st.caption(recommendation.get("reason", ""))

        st.divider()

        # ----------------------------------------------------
        # REPORT DOWNLOADS
        # ----------------------------------------------------

        st.subheader("Download Intelligence Reports")

        col1, col2 = st.columns(2)

        with col1:
            st.download_button(
                "Download Predictive Intelligence JSON",
                data=json.dumps(
                    predictive_report,
                    indent=4,
                    ensure_ascii=False
                ),
                file_name="predictive_tender_intelligence_report.json",
                mime="application/json"
            )

        with col2:
            st.download_button(
                "Download Explainable Intelligence JSON",
                data=json.dumps(
                    explainable_report,
                    indent=4,
                    ensure_ascii=False
                ),
                file_name="explainable_tender_intelligence_report.json",
                mime="application/json"
            )

        # ----------------------------------------------------
        # LIMITATIONS
        # ----------------------------------------------------

        st.subheader("Assessment Limitations")

        st.info(
            "These findings are based on five tender records and "
            "rule-based assessments. They are not trained ML predictions. "
            "Official tender documents must be manually verified."
        )


# ============================================================
# PAGE 6 — SMART ACTION PLANNER
# ============================================================

elif page == "Smart Action Planner":

    st.title("Smart Action Planner")
    st.caption(
        "Supplier-specific tender actions, priority management "
        "and task tracking."
    )

    if not has_permission(USER_ID, "shared_action_planner"):
        st.info(
            "The existing demonstration action records are "
            "restricted to the administrator."
        )
        st.stop()
    require_permission(USER_ID, "shared_action_planner")

    ACTION_PLAN_FILE = (
        BASE_DIR / "data" / "processed" /
        "action_planner" / "smart_action_plan.json"
    )

    ACTION_TRACKING_FILE = (
        BASE_DIR / "data" / "processed" /
        "action_planner" / "action_tracking.json"
    )

    action_plan = load_json(ACTION_PLAN_FILE)

    if not isinstance(action_plan, dict):

        st.warning("Smart Action Plan is not available.")
        st.info("Run src/smart_action_planner.py first.")

    else:

        actions = action_plan.get("actions", [])

        if not actions:

            st.warning("No actions are available.")

        else:

            # ------------------------------------------------
            # ACTION SUMMARY
            # ------------------------------------------------

            st.subheader("Action Summary")

            total_actions = len(actions)

            high_priority = sum(
                action.get("priority") in ["CRITICAL", "HIGH"]
                for action in actions
            )

            verification_required = sum(
                action.get("human_verification_required", False)
                for action in actions
            )

            pending_tasks = sum(
                action.get("task_status") == "PENDING"
                for action in actions
            )

            col1, col2, col3, col4 = st.columns(4)

            col1.metric("Total Actions", total_actions)
            col2.metric("High / Critical", high_priority)
            col3.metric("Verification Required", verification_required)
            col4.metric("Pending Tasks", pending_tasks)

            st.divider()

            # ------------------------------------------------
            # FILTERS
            # ------------------------------------------------

            st.subheader("Filter Actions")

            col1, col2, col3 = st.columns(3)

            tender_options = sorted(set(
                action.get("tender_id", "UNKNOWN")
                for action in actions
            ))

            priority_options = sorted(set(
                action.get("priority", "UNKNOWN")
                for action in actions
            ))

            status_options = sorted(set(
                action.get("task_status", "PENDING")
                for action in actions
            ))

            with col1:
                selected_tenders = st.multiselect(
                    "Select Tender",
                    tender_options,
                    default=tender_options
                )

            with col2:
                selected_priorities = st.multiselect(
                    "Select Priority",
                    priority_options,
                    default=priority_options
                )

            with col3:
                selected_statuses = st.multiselect(
                    "Task Status",
                    status_options,
                    default=status_options
                )

            filtered_actions = [
                action for action in actions
                if action.get("tender_id") in selected_tenders
                and action.get("priority") in selected_priorities
                and action.get("task_status", "PENDING") in selected_statuses
            ]

            st.write(
                f"Showing {len(filtered_actions)} of {total_actions} actions."
            )

            # ------------------------------------------------
            # ACTION TABLE
            # ------------------------------------------------

            st.subheader("Action Register")

            table_data = []

            for action in filtered_actions:

                table_data.append({
                    "Action ID": action.get("action_id"),
                    "Tender": action.get("tender_id"),
                    "Action": action.get("action_title"),
                    "Priority": action.get("priority"),
                    "Urgency": action.get("urgency_score"),
                    "Due Date": action.get("task_due_date"),
                    "Status": action.get("task_status"),
                    "Assigned To": action.get("assigned_to")
                })

            if table_data:

                st.dataframe(
                    pd.DataFrame(table_data),
                    width="stretch",
                    hide_index=True
                )

            else:
                st.info("No actions match the selected filters.")

            st.divider()

            # ------------------------------------------------
            # ACTION DETAILS
            # ------------------------------------------------

            st.subheader("Action Details")

            action_labels = {
                (
                    f"{a.get('tender_id')} | "
                    f"{a.get('action_title')} | "
                    f"{a.get('action_id')}"
                ): a
                for a in filtered_actions
            }

            if action_labels:

                selected_label = st.selectbox(
                    "Choose an action",
                    list(action_labels.keys())
                )

                selected_action = action_labels[selected_label]

                st.markdown(
                    f"**Priority:** {selected_action.get('priority')}"
                )

                st.markdown(
                    f"**Urgency Score:** "
                    f"{selected_action.get('urgency_score')}"
                )

                st.markdown(
                    f"**Recommended Action:** "
                    f"{selected_action.get('recommended_action')}"
                )

                st.markdown(
                    f"**Reason:** {selected_action.get('reason')}"
                )

                st.markdown(
                    f"**Supplier Impact:** "
                    f"{selected_action.get('supplier_impact')}"
                )

                st.markdown(
                    f"**Due Date:** {selected_action.get('task_due_date')}"
                )

                st.markdown(
                    f"**Human Verification Required:** "
                    f"{selected_action.get('human_verification_required')}"
                )

                with st.expander("Source Reports and Evidence"):

                    st.write("Source Reports")
                    st.json(selected_action.get("source_reports", []))

                    st.write("Source Pages")
                    st.write(selected_action.get("source_pages", []))

                    st.write("Detailed Explanations")
                    st.json(selected_action.get("explanations", []))

                # --------------------------------------------
                # TASK MANAGEMENT
                # --------------------------------------------

                st.subheader("Task Management")

                action_id = selected_action.get("action_id")

                status_options = [
                    "PENDING",
                    "IN_PROGRESS",
                    "COMPLETED",
                    "BLOCKED"
                ]

                current_status = selected_action.get(
                    "task_status", "PENDING"
                )

                status_index = (
                    status_options.index(current_status)
                    if current_status in status_options
                    else 0
                )

                new_status = st.selectbox(
                    "Task Status",
                    status_options,
                    index=status_index,
                    key=f"planner_status_{action_id}"
                )

                new_assignee = st.text_input(
                    "Assigned To",
                    value=selected_action.get("assigned_to", ""),
                    key=f"planner_assignee_{action_id}"
                )

                new_notes = st.text_area(
                    "Task Notes",
                    value=selected_action.get("task_notes", ""),
                    key=f"planner_notes_{action_id}"
                )

                if st.button(
                    "Save Task Updates",
                    key=f"save_action_{action_id}"
                ):

                    tracking = load_json(ACTION_TRACKING_FILE)

                    if not isinstance(tracking, dict):
                        tracking = {}

                    previous = tracking.get(action_id, {})

                    completed_at = previous.get("completed_at")

                    if new_status == "COMPLETED":
                        if current_status != "COMPLETED":
                            completed_at = datetime.now().isoformat(
                                timespec="seconds"
                            )
                    else:
                        completed_at = None

                    updated_tracking = {
                        "task_status": new_status,
                        "assigned_to": new_assignee,
                        "task_notes": new_notes,
                        "completed_at": completed_at,
                        "task_due_date": selected_action.get(
                            "task_due_date"
                        )
                    }

                    tracking[action_id] = updated_tracking

                    atomic_write_json(
                        ACTION_TRACKING_FILE,
                        tracking,
                        allowed_dir=ACTION_TRACKING_FILE.parent
                    )

                    for action in actions:
                        if action.get("action_id") == action_id:
                            action.update(updated_tracking)
                            break

                    atomic_write_json(
                        ACTION_PLAN_FILE,
                        action_plan,
                        allowed_dir=ACTION_PLAN_FILE.parent
                    )

                    st.success("Task updates saved successfully.")
                    st.rerun()

            else:
                st.info(
                    "Select filters that include at least one action "
                    "to view its details."
                )

            st.divider()


            # ------------------------------------------------
            # REPORT DOWNLOADS
            # ------------------------------------------------

            st.subheader("Download Action Reports")

            pdf_data = generate_pdf_report(
                "TENDER AI - Smart Action Planner Report",
                action_plan
            )

            col1, col2, col3 = st.columns(3)

            with col1:
                st.download_button(
                    "Download Action Plan JSON",
                    data=json.dumps(
                        action_plan,
                        indent=4,
                        ensure_ascii=False
                    ),
                    file_name="smart_action_plan.json",
                    mime="application/json"
                )

            with col2:
                csv_data = pd.DataFrame(actions).to_csv(
                    index=False
                )

                st.download_button(
                    "Download Action Plan CSV",
                    data=csv_data,
                    file_name="smart_action_plan.csv",
                    mime="text/csv"
                )

            with col3:
                st.download_button(
                    "Download Action Plan PDF",
                    data=pdf_data,
                    file_name="smart_action_plan.pdf",
                    mime="application/pdf"
                )



# ============================================================
# PAGE 6 — ABOUT PROJECT
# ============================================================

elif page == "My Action Planner":

    st.title("My Action Planner")

    st.caption(
        "Personalized action tasks generated from your uploaded tender."
    )

    if not USER_UPLOADED_REPORT_FILE.exists():

        st.info(
            "Upload and analyze an original tender and its corrigendum "
            "to generate your action plan."
        )

    else:

        user_report = load_json(USER_UPLOADED_REPORT_FILE)

        if not user_report:
            st.warning("Uploaded tender report is unavailable.")

        else:

            tasks = get_user_action_plan(USER_ID, user_report, actor_user_id=USER_ID)

            if not tasks:
                st.info("No action tasks were generated.")

            else:

                completed = sum(
                    1 for task in tasks
                    if task["task_status"] == "COMPLETED"
                )

                in_progress = sum(
                    1 for task in tasks
                    if task["task_status"] == "IN_PROGRESS"
                )

                col1, col2, col3 = st.columns(3)

                col1.metric("Total Actions", len(tasks))
                col2.metric("In Progress", in_progress)
                col3.metric("Completed", completed)

                st.divider()

                for task in tasks:

                    with st.expander(
                        f'{task["priority"]} | {task["title"]}'
                    ):

                        st.write(task["description"])

                        st.write(
                            "Task ID:", task["task_id"]
                        )

                        st.write(
                            "Change Status:",
                            task.get("change_status", "N/A")
                        )

                        st.write(
                            "Evidence Verified:",
                            task.get("evidence_verified", False)
                        )

                        current_status = task["task_status"]

                        new_status = st.selectbox(
                            "Task Status",
                            ["PENDING", "IN_PROGRESS", "COMPLETED"],
                            index=[
                                "PENDING",
                                "IN_PROGRESS",
                                "COMPLETED"
                            ].index(current_status),
                            key=f'user_task_{task["task_id"]}'
                        )

                        if new_status != current_status:

                            update_user_action_status(
                                USER_ID,
                                task["task_id"],
                                new_status,
                                actor_user_id=USER_ID,
                            )

                            st.rerun()

                st.warning(
                    "All generated actions are preliminary. "
                    "Verify official tender documents before decisions."
                )

elif page == "User Management":

    try:
        require_permission(USER_ID, "user_management")
    except PermissionError as auth_error:
        st.error(f"Access denied: {auth_error}")
        st.stop()

    st.title("User Management")
    st.caption(
        "Administrator control panel for account status, role assignments, "
        "and active session revocation."
    )

    try:
        registered_users = list_users_for_admin(USER_ID)
    except PermissionError as auth_error:
        st.error(f"Access denied: {auth_error}")
        st.stop()

    total_users = len(registered_users)
    active_users = sum(1 for u in registered_users if u["is_active"])
    verified_users = sum(1 for u in registered_users if u["email_verified"])
    admin_users = sum(1 for u in registered_users if u["role"] == ROLE_ADMIN)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Registered Users", total_users)
    m2.metric("Active Accounts", active_users)
    m3.metric("Verified Emails", verified_users)
    m4.metric("Administrators", admin_users)

    st.divider()
    st.subheader("Registered Accounts")

    if registered_users:
        safe_rows = [
            {
                "ID": u["id"],
                "Full Name": u["full_name"],
                "Email": u["email"],
                "Role": u["role"],
                "Verified": "Yes" if u["email_verified"] else "No",
                "Status": "Active" if u["is_active"] else "Deactivated",
                "Active Sessions": u["active_sessions"],
                "Created (UTC)": u["created_at"],
            }
            for u in registered_users
        ]
        st.dataframe(
            pd.DataFrame(safe_rows),
            width="stretch",
            hide_index=True,
        )

        st.divider()
        st.subheader("Manage Account")

        user_options = {
            f"#{u['id']} — {u['full_name']} ({u['email']}) [{u['role']}]": u
            for u in registered_users
        }
        selected_label = st.selectbox(
            "Select User Account",
            list(user_options.keys()),
            key="admin_selected_user",
        )
        target_user = user_options[selected_label]

        c1, c2, c3 = st.columns(3)

        with c1:
            st.markdown("**Role Management**")
            new_role = st.selectbox(
                "Assign Role",
                [ROLE_USER, ROLE_ADMIN],
                index=0 if target_user["role"] == ROLE_USER else 1,
                key=f"admin_role_{target_user['id']}",
            )
            if st.button("Update Role", key=f"admin_btn_role_{target_user['id']}", width="stretch"):
                try:
                    result = set_user_role(USER_ID, target_user["id"], new_role)
                    st.success(
                        f"Role updated from '{result['old_role']}' to '{result['new_role']}'. "
                        "Active sessions for this user have been revoked."
                    )
                    st.rerun()
                except (PermissionError, ValueError) as err:
                    st.error(str(err))

        with c2:
            st.markdown("**Account Status**")
            target_status_label = "Deactivate Account" if target_user["is_active"] else "Activate Account"
            new_active = not target_user["is_active"]
            if st.button(target_status_label, key=f"admin_btn_status_{target_user['id']}", width="stretch"):
                try:
                    set_user_active_status(USER_ID, target_user["id"], new_active)
                    st.success(
                        f"Account #{target_user['id']} is now "
                        f"{'Active' if new_active else 'Deactivated'}."
                    )
                    st.rerun()
                except (PermissionError, ValueError) as err:
                    st.error(str(err))

        with c3:
            st.markdown("**Session Control**")
            st.caption(f"Active sessions: {target_user['active_sessions']}")
            if st.button("Revoke All Sessions", key=f"admin_btn_revoke_{target_user['id']}", width="stretch"):
                try:
                    revoked = admin_revoke_user_sessions(USER_ID, target_user["id"])
                    st.success(f"Revoked {revoked} active session(s) for user #{target_user['id']}.")
                    st.rerun()
                except (PermissionError, ValueError) as err:
                    st.error(str(err))
    else:
        st.info("No registered users found.")


elif page == "Security Audit Dashboard":

    try:
        require_permission(USER_ID, "security_audit")
    except PermissionError as auth_error:
        st.error(f"Access denied: {auth_error}")
        st.stop()

    st.title("Security Audit Dashboard")
    st.caption(
        "Immutable, hash-chained security event log restricted to administrators."
    )

    try:
        integrity = check_security_audit_integrity(USER_ID)
    except PermissionError as auth_error:
        st.error(f"Access denied: {auth_error}")
        st.stop()

    if integrity["valid"]:
        st.success(
            f"Audit Log Integrity: VERIFIED ({integrity['total_events']} events)"
        )
    else:
        st.error(
            f"Audit Log Integrity: TAMPERING DETECTED "
            f"({len(integrity['tampered_event_ids'])} invalid entries)"
        )

    st.divider()

    f1, f2, f3 = st.columns(3)
    with f1:
        event_filter = st.selectbox(
            "Event Type",
            [
                "ALL",
                "LOGIN_SUCCESS",
                "LOGIN_FAILED",
                "LOGOUT",
                "UNAUTHORIZED_ACCESS",
                "PERMISSION_DENIED",
                "ROLE_CHANGED",
                "ROLE_CHANGE_BLOCKED",
                "ACCOUNT_ACTIVATED",
                "ACCOUNT_DEACTIVATED",
                "ACCOUNT_STATUS_BLOCKED",
                "SESSION_EXPIRED",
                "SESSION_REVOKED",
                "PASSWORD_RESET",
                "ADMIN_LIST_USERS",
            ],
            key="audit_event_filter",
        )
    with f2:
        result_filter = st.selectbox(
            "Action Result",
            ["ALL", "SUCCESS", "DENIED", "FAILED", "INFO"],
            key="audit_result_filter",
        )
    with f3:
        limit_value = st.number_input(
            "Max Events",
            min_value=10,
            max_value=1000,
            value=200,
            step=10,
            key="audit_limit_filter",
        )

    try:
        audit_events = get_security_audit_logs(
            USER_ID,
            limit=int(limit_value),
            event_type=None if event_filter == "ALL" else event_filter,
            action_result=None if result_filter == "ALL" else result_filter,
        )
    except PermissionError as auth_error:
        st.error(f"Access denied: {auth_error}")
        st.stop()

    if audit_events:
        audit_rows = [
            {
                "Timestamp (UTC)": e["timestamp_utc"],
                "Event ID": e["event_id"],
                "Event Type": e["event_type"],
                "Result": e["action_result"],
                "Actor ID": e["actor_user_id"] or "N/A",
                "Target ID": e["target_user_id"] or "N/A",
                "Metadata": json.dumps(e["metadata"], ensure_ascii=False),
            }
            for e in audit_events
        ]
        st.dataframe(
            pd.DataFrame(audit_rows),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No audit events match the selected filters.")


elif page == "About Project":

    st.title("About TENDER AI")

    st.subheader(
        "Intelligent Tender Change & Bid Impact Intelligence Platform"
    )

    st.write(
        "TENDER AI compares original tender documents with revised "
        "corrigenda, identifies important changes, and provides "
        "preliminary supplier impact analysis."
    )

    st.divider()

    st.subheader("Core Technologies")

    st.markdown("""
    - Python
    - Streamlit
    - Sentence Transformers
    - Scikit-learn
    - PyMuPDF
    - Pandas
    - RapidFuzz
    - ReportLab
    """)

    st.subheader("Main Capabilities")

    st.markdown("""
    1. Tender PDF upload and validation
    2. PDF text extraction
    3. Clause segmentation
    4. Semantic clause matching
    5. Field value comparison
    6. Change direction analysis
    7. Supplier impact assessment
    8. JSON report generation
    9. CSV report generation
    10. PDF report generation
    """)

    st.warning(
        "TENDER AI provides decision support. It does not replace "
        "official tender documents or human procurement review."
    )


# ============================================================
# FOOTER
# ============================================================

st.divider()

st.caption(
    "TENDER AI | Intelligent Tender Change & Bid Impact Platform"
)
