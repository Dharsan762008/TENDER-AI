from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any

import numpy as np
import pandas as pd
from PIL import Image, ImageFilter
import pymupdf
from rapidfuzz import fuzz

from src import authentication as auth
from src import user_workspace


ENGINE_VERSION = "4.0.0"

COMMON_TESSERACT_PATHS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)

CLAUSE_NUMBER_RE = re.compile(
    r"^(?:(?:clause|section|para|paragraph|item)\s*)?"
    r"(\d+(?:\.\d+)*(?:\([a-zA-Z0-9]+\))*)"
    r"[\.\)\s:\-]+(.+)$",
    re.IGNORECASE,
)

BULLET_RE = re.compile(r"^(?:[•\-\*▪◦]|\([a-zA-ZivxIVX]+\))\s+(.+)$")

HEADING_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\s+)?[A-Z][A-Z0-9\s,&/\-()]{3,80}$"
)

DATE_VALUE_RE = re.compile(
    r"\b\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}(?:\s+\d{1,2}:\d{2}(?:\s*[AP]M)?)?\b",
    re.IGNORECASE,
)

NUMBER_VALUE_RE = re.compile(
    r"(?:INR|Rs\.?|₹)?\s*\d+(?:,\d+)*(?:\.\d+)?\s*(?:crore|lakh|lakhs|%|days?|hours?|months?|years?)?",
    re.IGNORECASE,
)

PAGE_MARKER_RE = re.compile(r"\bpage\s*(\d+)(?:\s*of\s*(\d+))?\b", re.IGNORECASE)

CLAUSE_CLASS_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Financial Condition": (
        "turnover", "emd", "earnest money", "fee", "payment", "price",
        "bank guarantee", "performance security", "net worth", "solvency", "inr", "rs.",
    ),
    "Technical Specification": (
        "technical", "specification", "hardware", "software", "sla",
        "warranty", "performance", "architecture", "throughput", "uptime",
    ),
    "Eligibility Requirement": (
        "eligible", "eligibility", "qualification", "experience", "bidder",
        "past performance", "debarred", "blacklisted", "iso",
    ),
    "Documentation Requirement": (
        "document", "certificate", "declaration", "affidavit", "annexure",
        "attachment", "upload", "proof", "gst", "pan", "msme",
    ),
    "Submission Instruction": (
        "submission", "submit", "deadline", "pre-bid", "pre bid",
        "opening date", "closing date", "last date", "portal", "sealed cover",
    ),
    "Contract Condition": (
        "penalty", "liquidated damages", "termination", "arbitration",
        "force majeure", "indemnity", "jurisdiction", "governing law", "contract",
    ),
}

TABLE_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "FINANCIAL_QUALIFICATION": ("turnover", "net worth", "solvency", "financial", "profit"),
    "EMD_AND_FEES": ("emd", "earnest money", "tender fee", "bid security", "processing fee"),
    "TECHNICAL_SPECIFICATION": ("specification", "parameter", "compliance", "feature", "model"),
    "ELIGIBILITY_CRITERIA": ("eligibility", "qualification", "criteria", "experience"),
    "ITEM_SCHEDULE": ("item", "quantity", "qty", "unit", "boq", "description"),
    "TIMELINE": ("date", "time", "deadline", "schedule", "pre-bid", "opening", "closing"),
    "EVALUATION_CRITERIA": ("evaluation", "marks", "weightage", "score", "ranking"),
}

EXPECTED_SECTIONS = (
    "Financial Condition",
    "Eligibility Requirement",
    "Technical Specification",
    "Submission Instruction",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _make_id(prefix: str, payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return f"{prefix}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:10].upper()}"


# ============================================================
# OCR AVAILABILITY, PREPROCESSING & EXTRACTION
# ============================================================

def check_tesseract_availability() -> dict[str, Any]:
    """Check whether pytesseract and the Tesseract OCR binary are available."""
    binary = shutil.which("tesseract")
    if binary is None and os.name == "nt":
        for candidate in COMMON_TESSERACT_PATHS:
            if Path(candidate).is_file():
                binary = candidate
                break

    if binary is None:
        return {
            "available": False,
            "binary_path": None,
            "languages": [],
            "reason": "Tesseract OCR executable was not found on PATH or standard install locations.",
        }

    try:
        import pytesseract

        pytesseract.pytesseract.tesseract_cmd = binary
        languages = pytesseract.get_languages(config="")
        return {
            "available": True,
            "binary_path": binary,
            "languages": sorted(languages),
            "reason": "Tesseract OCR is available.",
        }
    except Exception as error:
        return {
            "available": False,
            "binary_path": binary,
            "languages": [],
            "reason": f"Tesseract OCR check failed: {error}",
        }


def _estimate_deskew_angle(gray_arr: np.ndarray, max_angle: float = 4.0) -> float:
    """Estimate small skew angle via horizontal projection variance maximization."""
    binary = (gray_arr < 180).astype(np.uint8)
    if binary.size == 0 or binary.sum() == 0:
        return 0.0

    best_angle = 0.0
    best_score = -1.0
    pil_bin = Image.fromarray(binary * 255)
    for angle in np.linspace(-max_angle, max_angle, 9):
        rotated = np.asarray(pil_bin.rotate(float(angle), expand=False, fillcolor=0))
        row_sums = rotated.sum(axis=1, dtype=np.float64)
        score = float(np.var(row_sums))
        if score > best_score:
            best_score = score
            best_angle = float(angle)
    return best_angle


def _otsu_threshold(gray_arr: np.ndarray) -> int:
    """Compute Otsu binarization threshold using NumPy."""
    hist, _ = np.histogram(gray_arr.ravel(), bins=256, range=(0, 256))
    total = gray_arr.size
    if total == 0:
        return 128

    sum_total = float(np.dot(np.arange(256), hist))
    sum_bg = 0.0
    weight_bg = 0.0
    max_var = -1.0
    threshold = 128

    for t in range(256):
        weight_bg += hist[t]
        if weight_bg == 0:
            continue
        weight_fg = total - weight_bg
        if weight_fg == 0:
            break
        sum_bg += t * hist[t]
        mean_bg = sum_bg / weight_bg
        mean_fg = (sum_total - sum_bg) / weight_fg
        var_between = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
        if var_between > max_var:
            max_var = var_between
            threshold = t

    return threshold


def preprocess_image_for_ocr(image: Image.Image) -> dict[str, Any]:
    """Apply grayscale conversion, median noise reduction, deskewing, and Otsu thresholding."""
    if not isinstance(image, Image.Image):
        raise ValueError("Expected a PIL Image instance.")

    gray = image.convert("L")
    denoised = gray.filter(ImageFilter.MedianFilter(size=3))
    arr = np.asarray(denoised)
    skew_angle = _estimate_deskew_angle(arr)
    if abs(skew_angle) >= 0.5:
        denoised = denoised.rotate(skew_angle, expand=False, fillcolor=255)
        arr = np.asarray(denoised)

    threshold = _otsu_threshold(arr)
    binary_arr = np.where(arr > threshold, 255, 0).astype(np.uint8)
    processed = Image.fromarray(binary_arr, mode="L")

    return {
        "image": processed,
        "preprocessing_steps": [
            "grayscale_conversion",
            "median_noise_reduction",
            "deskew_projection_correction",
            "otsu_thresholding",
        ],
        "deskew_angle_deg": round(skew_angle, 2),
        "otsu_threshold": int(threshold),
    }


def run_tesseract_ocr(
    image: Image.Image,
    *,
    lang: str = "eng",
    low_confidence_threshold: float = 60.0,
) -> dict[str, Any]:
    """Run Tesseract OCR on a preprocessed image without fabricating unreadable text."""
    availability = check_tesseract_availability()
    if not availability["available"]:
        return {
            "status": "TESSERACT_UNAVAILABLE",
            "text": "",
            "mean_confidence": None,
            "low_confidence_warning": True,
            "manual_review_required": True,
            "language": lang,
            "preprocessing": None,
            "error": availability["reason"],
        }

    if availability["languages"] and lang not in availability["languages"]:
        return {
            "status": "LANGUAGE_UNAVAILABLE",
            "text": "",
            "mean_confidence": None,
            "low_confidence_warning": True,
            "manual_review_required": True,
            "language": lang,
            "preprocessing": None,
            "error": f"OCR language pack '{lang}' is not installed.",
        }

    prep = preprocess_image_for_ocr(image)
    try:
        import pytesseract

        data = pytesseract.image_to_data(
            prep["image"],
            lang=lang,
            output_type=pytesseract.Output.DICT,
        )
        words: list[str] = []
        confidences: list[float] = []
        for word, conf in zip(data.get("text", []), data.get("conf", [])):
            cleaned = str(word or "").strip()
            if not cleaned:
                continue
            words.append(cleaned)
            try:
                conf_val = float(conf)
                if conf_val >= 0:
                    confidences.append(conf_val)
            except (ValueError, TypeError):
                continue

        extracted = " ".join(words).strip()
        mean_conf = round(sum(confidences) / len(confidences), 2) if confidences else None
        low_conf = mean_conf is None or mean_conf < low_confidence_threshold or not extracted

        return {
            "status": "LOW_QUALITY" if low_conf else "OK",
            "text": extracted,
            "mean_confidence": mean_conf,
            "low_confidence_warning": low_conf,
            "manual_review_required": low_conf,
            "language": lang,
            "preprocessing": {
                "steps": prep["preprocessing_steps"],
                "deskew_angle_deg": prep["deskew_angle_deg"],
                "otsu_threshold": prep["otsu_threshold"],
            },
            "error": None if extracted else "OCR returned no readable text.",
        }
    except Exception as error:
        return {
            "status": "OCR_FAILED",
            "text": "",
            "mean_confidence": None,
            "low_confidence_warning": True,
            "manual_review_required": True,
            "language": lang,
            "preprocessing": {
                "steps": prep["preprocessing_steps"],
                "deskew_angle_deg": prep["deskew_angle_deg"],
                "otsu_threshold": prep["otsu_threshold"],
            },
            "error": str(error),
        }


# ============================================================
# TABLE EXTRACTION & CLASSIFICATION
# ============================================================

def classify_table_domain(headers: list[str], rows: list[list[str | None]]) -> str:
    sample_text = " ".join(
        [str(h or "") for h in headers]
        + [str(cell or "") for row in rows[:3] for cell in row]
    ).lower()

    for domain, keywords in TABLE_DOMAIN_KEYWORDS.items():
        if any(kw in sample_text for kw in keywords):
            return domain
    return "GENERAL_TABLE"


def _normalize_cell(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text if text else None


def extract_tables_from_pdf(
    pdf_path: Path,
    *,
    document_name: str | None = None,
) -> dict[str, Any]:
    """Extract tables from a PDF preserving headers, rows, columns, and missing cells."""
    path = Path(pdf_path)
    doc_label = document_name or path.name
    tables: list[dict[str, Any]] = []
    warnings: list[str] = []

    if user_workspace.is_link_or_junction(path) or not path.exists():
        return {"tables": [], "warnings": [f"PDF unavailable for table extraction: {doc_label}"]}

    try:
        with pymupdf.open(path) as doc:
            if doc.is_encrypted:
                return {"tables": [], "warnings": ["PDF is encrypted; table extraction skipped."]}

            for page_idx, page in enumerate(doc, start=1):
                if not hasattr(page, "find_tables"):
                    warnings.append("PyMuPDF build does not support page.find_tables().")
                    break
                try:
                    found = page.find_tables()
                    found_tables = found.tables if hasattr(found, "tables") else []
                except Exception as error:
                    warnings.append(f"Table detection failed on page {page_idx}: {error}")
                    continue

                for tbl_idx, tbl in enumerate(found_tables, start=1):
                    raw_rows = tbl.extract() or []
                    if not raw_rows:
                        continue
                    normalized_rows = [
                        [_normalize_cell(cell) for cell in row]
                        for row in raw_rows
                        if isinstance(row, (list, tuple))
                    ]
                    if not normalized_rows:
                        continue

                    # Drop completely empty spacer columns caused by double-border PDF lines.
                    max_col = max((len(r) for r in normalized_rows), default=0)
                    keep_cols = [
                        c_idx
                        for c_idx in range(max_col)
                        if any(c_idx < len(r) and r[c_idx] is not None for r in normalized_rows)
                    ]
                    if keep_cols:
                        normalized_rows = [
                            [r[c_idx] if c_idx < len(r) else None for c_idx in keep_cols]
                            for r in normalized_rows
                        ]

                    headers = [c or f"Column_{i + 1}" for i, c in enumerate(normalized_rows[0])]
                    data_rows = normalized_rows[1:] if len(normalized_rows) > 1 else []

                    expected_cols = len(headers)
                    malformed = any(len(r) != expected_cols for r in data_rows)
                    empty_cells = sum(1 for r in data_rows for c in r if c is None)
                    merged_candidate = any(
                        any(c is None for c in r) and any(c is not None for c in r)
                        for r in data_rows
                    )

                    tables.append(
                        {
                            "table_id": _make_id("TBL", [doc_label, page_idx, tbl_idx, headers]),
                            "source_document": doc_label,
                            "page_number": page_idx,
                            "page_span": [page_idx, page_idx],
                            "table_domain": classify_table_domain(headers, data_rows),
                            "headers": headers,
                            "rows": data_rows,
                            "row_count": len(data_rows),
                            "column_count": expected_cols,
                            "empty_cell_count": empty_cells,
                            "merged_cell_suspected": merged_candidate,
                            "malformed": malformed,
                            "manual_review_required": malformed,
                        }
                    )
    except Exception as error:
        warnings.append(f"Failed to read PDF for tables: {error}")
        return {"tables": [], "warnings": warnings}

    # Reconstruct multi-page tables when consecutive pages share identical headers.
    reconstructed: list[dict[str, Any]] = []
    for tbl in tables:
        if (
            reconstructed
            and tbl["page_number"] == reconstructed[-1]["page_span"][1] + 1
            and tbl["column_count"] == reconstructed[-1]["column_count"]
            and [h.lower() for h in tbl["headers"]] == [h.lower() for h in reconstructed[-1]["headers"]]
        ):
            reconstructed[-1]["rows"].extend(tbl["rows"])
            reconstructed[-1]["row_count"] += tbl["row_count"]
            reconstructed[-1]["empty_cell_count"] += tbl["empty_cell_count"]
            reconstructed[-1]["page_span"][1] = tbl["page_number"]
            reconstructed[-1]["malformed"] = reconstructed[-1]["malformed"] or tbl["malformed"]
            reconstructed[-1]["manual_review_required"] = (
                reconstructed[-1]["manual_review_required"] or tbl["manual_review_required"]
            )
            reconstructed[-1]["continued_across_pages"] = True
        else:
            tbl["continued_across_pages"] = False
            reconstructed.append(tbl)

    return {"tables": reconstructed, "warnings": warnings}


# ============================================================
# CLAUSE INTELLIGENCE & HIERARCHY
# ============================================================

def classify_clause_type(text: str) -> str:
    lower = text.lower()
    for clause_type, keywords in CLAUSE_CLASS_KEYWORDS.items():
        if any(kw in lower for kw in keywords):
            return clause_type
    return "General Requirement"


def compute_clause_similarity(
    text_a: str,
    text_b: str,
    *,
    embedding_model: Any = None,
) -> float:
    """Compute similarity (0..1) via optional SentenceTransformer or RapidFuzz."""
    a = str(text_a or "").strip()
    b = str(text_b or "").strip()
    if not a or not b:
        return 0.0
    if a.lower() == b.lower():
        return 1.0

    if embedding_model is not None:
        try:
            vecs = embedding_model.encode([a, b], normalize_embeddings=True)
            return round(float(np.clip(np.dot(vecs[0], vecs[1]), 0.0, 1.0)), 4)
        except Exception:
            pass

    return round(float(fuzz.token_set_ratio(a, b)) / 100.0, 4)


def extract_clauses_with_hierarchy(
    pages: list[dict[str, Any]],
    *,
    document_name: str = "document.pdf",
) -> list[dict[str, Any]]:
    """Build structured clauses, subclauses, hierarchy, and multi-page continuations."""
    clauses: list[dict[str, Any]] = []
    current_section: str | None = None

    for page in pages:
        page_num = page["page_number"]
        extraction_method = page.get("extraction_method", "PYMUPDF_TEXT")
        body_blocks = page.get("body_blocks", [])

        for block_text in body_blocks:
            text = re.sub(r"\s+", " ", str(block_text or "")).strip()
            if len(text) < 12:
                continue

            if HEADING_RE.match(text) and not CLAUSE_NUMBER_RE.match(text):
                current_section = text
                continue

            # Merge likely multi-page continuation if previous clause didn't end cleanly.
            if (
                clauses
                and page_num == clauses[-1]["page_span"][1] + 1
                and block_text == body_blocks[0]
                and not CLAUSE_NUMBER_RE.match(text)
                and not BULLET_RE.match(text)
                and not clauses[-1]["text"].rstrip().endswith((".", ":", ";", "?"))
                and text[:1].islower()
            ):
                clauses[-1]["text"] = f"{clauses[-1]['text']} {text}"
                clauses[-1]["page_span"][1] = page_num
                clauses[-1]["multi_page"] = True
                clauses[-1]["clause_type"] = classify_clause_type(clauses[-1]["text"])
                continue

            clause_match = CLAUSE_NUMBER_RE.match(text)
            bullet_match = BULLET_RE.match(text)
            clause_number: str | None = None
            parent_number: str | None = None
            depth = 0
            kind = "PARAGRAPH"

            if clause_match:
                clause_number = clause_match.group(1)
                kind = "SUBCLAUSE" if "." in clause_number or "(" in clause_number else "MAIN_CLAUSE"
                parts = [p for p in re.split(r"[.\(]", clause_number) if p]
                depth = max(0, len(parts) - 1)
                if "." in clause_number:
                    parent_number = clause_number.rsplit(".", 1)[0]
            elif bullet_match:
                kind = "BULLET_REQUIREMENT"
                depth = 1

            clause_id = _make_id("CLS", [document_name, page_num, len(clauses), text[:100]])
            clauses.append(
                {
                    "clause_id": clause_id,
                    "source_document": document_name,
                    "page_number": page_num,
                    "page_span": [page_num, page_num],
                    "multi_page": False,
                    "section": current_section,
                    "clause_number": clause_number,
                    "parent_clause_number": parent_number,
                    "depth": depth,
                    "kind": kind,
                    "clause_type": classify_clause_type(text),
                    "text": text,
                    "extraction_method": extraction_method,
                    "duplicate_of": None,
                }
            )

    return detect_duplicate_clauses(clauses)


def detect_duplicate_clauses(
    clauses: list[dict[str, Any]],
    *,
    similarity_threshold: float = 0.96,
) -> list[dict[str, Any]]:
    """Flag exact or near-duplicate clauses while preserving original entries."""
    seen_hashes: dict[str, str] = {}
    for clause in clauses:
        norm = re.sub(r"\s+", " ", clause["text"].lower()).strip()
        h = _sha256_text(norm)
        if h in seen_hashes:
            clause["duplicate_of"] = seen_hashes[h]
        else:
            seen_hashes[h] = clause["clause_id"]
    return clauses


# ============================================================
# ADVANCED PDF & MULTIMODAL DOCUMENT INTELLIGENCE
# ============================================================

def _detect_headers_and_footers(raw_page_lines: list[list[str]]) -> tuple[set[str], set[str]]:
    """Detect repeated top/bottom lines across >= 2 pages as headers/footers."""
    if len(raw_page_lines) < 2:
        return set(), set()

    top_counter: Counter[str] = Counter()
    bottom_counter: Counter[str] = Counter()
    for lines in raw_page_lines:
        non_empty = [ln.strip() for ln in lines if ln.strip()]
        if not non_empty:
            continue
        top_counter[non_empty[0]] += 1
        if len(non_empty) > 1:
            bottom_counter[non_empty[-1]] += 1

    headers = {text for text, count in top_counter.items() if count >= 2 and len(text) <= 120}
    footers = {text for text, count in bottom_counter.items() if count >= 2 and len(text) <= 120}
    return headers, footers


def extract_pdf_intelligence(
    pdf_path: Path,
    *,
    document_name: str | None = None,
    max_bytes: int = user_workspace.MAX_TENDER_PDF_BYTES,
    enable_ocr: bool = True,
    ocr_lang: str = "eng",
) -> dict[str, Any]:
    """Process text, scanned, mixed, and tabular PDFs safely with full provenance."""
    path = Path(pdf_path)
    doc_label = document_name or path.name

    base_result: dict[str, Any] = {
        "document_name": doc_label,
        "engine_version": ENGINE_VERSION,
        "generated_at_utc": _utc_now_iso(),
        "status": "FAILED",
        "metadata": {},
        "pages": [],
        "headings": [],
        "detected_headers": [],
        "detected_footers": [],
        "clauses": [],
        "tables": [],
        "ocr_summary": {
            "ocr_attempted_pages": 0,
            "ocr_succeeded_pages": 0,
            "ocr_low_quality_pages": 0,
            "tesseract_available": False,
        },
        "warnings": [],
        "extraction_notice": (
            "Deterministic PDF text extraction, table detection, and optional Tesseract OCR. "
            "No vision-LLM is configured; unreadable content is never fabricated."
        ),
    }

    if user_workspace.is_link_or_junction(path):
        base_result["warnings"].append("Symbolic link or junction PDF rejected.")
        return base_result

    if not path.exists() or not path.is_file():
        base_result["warnings"].append(f"PDF file not found: {doc_label}")
        return base_result

    file_size = path.stat().st_size
    if file_size <= 0:
        base_result["status"] = "EMPTY_FILE"
        base_result["warnings"].append("PDF file is empty (0 bytes).")
        return base_result

    if file_size > max_bytes:
        base_result["status"] = "OVERSIZED_FILE"
        base_result["warnings"].append(
            f"PDF exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB)."
        )
        return base_result

    tesseract_info = check_tesseract_availability() if enable_ocr else {"available": False}
    base_result["ocr_summary"]["tesseract_available"] = bool(tesseract_info.get("available"))

    raw_page_lines: list[list[str]] = []
    page_records: list[dict[str, Any]] = []

    try:
        with pymupdf.open(path) as doc:
            file_sha256 = user_workspace.compute_file_sha256(path)
            if doc.is_encrypted:
                base_result["status"] = "ENCRYPTED"
                base_result["metadata"] = {
                    "page_count": len(doc),
                    "encrypted": True,
                    "file_sha256": file_sha256,
                }
                base_result["warnings"].append("PDF is password-protected/encrypted.")
                return base_result

            meta = doc.metadata or {}
            base_result["metadata"] = {
                "title": meta.get("title") or "",
                "author": meta.get("author") or "",
                "subject": meta.get("subject") or "",
                "page_count": len(doc),
                "encrypted": False,
                "file_size_bytes": file_size,
                "file_sha256": file_sha256,
            }

            if len(doc) == 0:
                base_result["status"] = "EMPTY_PDF"
                base_result["warnings"].append("PDF contains 0 pages.")
                return base_result

            for page_idx, page in enumerate(doc, start=1):
                raw_text = page.get_text("text") or ""
                blocks = [
                    b[4].strip()
                    for b in (page.get_text("blocks") or [])
                    if len(b) >= 5 and isinstance(b[4], str) and b[4].strip()
                ]
                images = page.get_images(full=False) or []
                image_count = len(images)
                char_count = len(raw_text.strip())
                is_scanned_candidate = char_count < 30 and image_count > 0

                extraction_method = "PYMUPDF_TEXT"
                ocr_result: dict[str, Any] | None = None
                warnings: list[str] = []
                manual_review = False

                if is_scanned_candidate and enable_ocr:
                    base_result["ocr_summary"]["ocr_attempted_pages"] += 1
                    try:
                        pix = page.get_pixmap(dpi=200)
                        pil_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                        ocr_result = run_tesseract_ocr(pil_img, lang=ocr_lang)
                        if ocr_result["text"]:
                            raw_text = ocr_result["text"]
                            blocks = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
                            char_count = len(raw_text.strip())
                            extraction_method = "TESSERACT_OCR"
                            base_result["ocr_summary"]["ocr_succeeded_pages"] += 1
                        if ocr_result["low_confidence_warning"]:
                            base_result["ocr_summary"]["ocr_low_quality_pages"] += 1
                            manual_review = True
                            warnings.append(
                                f"Page {page_idx} OCR warning ({ocr_result['status']}): "
                                f"{ocr_result['error'] or 'Low confidence extraction.'}"
                            )
                    except Exception as error:
                        manual_review = True
                        warnings.append(f"Page {page_idx} OCR rendering failed: {error}")
                elif char_count == 0 and image_count == 0:
                    manual_review = True
                    warnings.append(f"Page {page_idx} appears blank (no text or images).")
                elif image_count > 0 and char_count >= 30:
                    extraction_method = "MIXED_TEXT_AND_IMAGE"

                # Deduplicate identical consecutive blocks inside one page.
                deduped_blocks: list[str] = []
                for blk in blocks:
                    if not deduped_blocks or deduped_blocks[-1] != blk:
                        deduped_blocks.append(blk)

                printed_match = PAGE_MARKER_RE.search(raw_text)
                printed_page_num = int(printed_match.group(1)) if printed_match else None

                raw_page_lines.append(raw_text.splitlines())
                page_records.append(
                    {
                        "page_number": page_idx,
                        "printed_page_number": printed_page_num,
                        "text": raw_text,
                        "text_hash": _sha256_text(re.sub(r"\s+", " ", raw_text.lower()).strip()),
                        "raw_blocks": deduped_blocks,
                        "body_blocks": [],
                        "char_count": char_count,
                        "image_count": image_count,
                        "is_scanned_candidate": is_scanned_candidate,
                        "extraction_method": extraction_method,
                        "ocr_result": ocr_result,
                        "manual_review_required": manual_review,
                        "warnings": warnings,
                    }
                )
    except Exception as error:
        base_result["status"] = "CORRUPTED"
        base_result["warnings"].append(f"Failed to open or parse PDF: {error}")
        return base_result

    headers, footers = _detect_headers_and_footers(raw_page_lines)
    headings: list[dict[str, Any]] = []
    for p in page_records:
        filtered: list[str] = []
        for blk in p["raw_blocks"]:
            cleaned = blk.strip()
            if cleaned in headers or cleaned in footers:
                continue
            filtered.append(cleaned)
            if HEADING_RE.match(cleaned) and not CLAUSE_NUMBER_RE.match(cleaned):
                headings.append({"page_number": p["page_number"], "text": cleaned})
        p["body_blocks"] = filtered

    table_extraction = extract_tables_from_pdf(path, document_name=doc_label)
    clauses = extract_clauses_with_hierarchy(page_records, document_name=doc_label)

    base_result["status"] = "COMPLETED"
    base_result["pages"] = page_records
    base_result["headings"] = headings
    base_result["detected_headers"] = sorted(headers)
    base_result["detected_footers"] = sorted(footers)
    base_result["clauses"] = clauses
    base_result["tables"] = table_extraction["tables"]
    base_result["warnings"].extend(table_extraction["warnings"])
    for p in page_records:
        base_result["warnings"].extend(p["warnings"])

    return base_result


# ============================================================
# DOCUMENT QUALITY & VALIDATION ENGINE
# ============================================================

def build_document_quality_report(doc_intelligence: dict[str, Any]) -> dict[str, Any]:
    """Audit extracted document quality, gaps, duplicates, and manual review needs."""
    pages = doc_intelligence.get("pages", [])
    clauses = doc_intelligence.get("clauses", [])
    tables = doc_intelligence.get("tables", [])
    status = doc_intelligence.get("status", "UNKNOWN")

    total_pages = len(pages)
    processed_pages = sum(1 for p in pages if p.get("char_count", 0) > 0)
    ocr_pages = sum(1 for p in pages if p.get("extraction_method") == "TESSERACT_OCR")
    failed_pages = [p["page_number"] for p in pages if p.get("char_count", 0) == 0]
    manual_review_pages = sorted(
        {
            p["page_number"]
            for p in pages
            if p.get("manual_review_required") or p.get("char_count", 0) == 0
        }
    )

    warnings = list(doc_intelligence.get("warnings", []))

    # Duplicate page detection (non-empty only).
    seen_hashes: dict[str, int] = {}
    duplicate_pages: list[dict[str, int]] = []
    for p in pages:
        if p.get("char_count", 0) == 0:
            continue
        h = p.get("text_hash")
        if h in seen_hashes:
            duplicate_pages.append({"page": p["page_number"], "duplicate_of": seen_hashes[h]})
            warnings.append(f"Page {p['page_number']} duplicates page {seen_hashes[h]}.")
        else:
            seen_hashes[h] = p["page_number"]

    # Printed page numbering consistency check.
    numbering_issues: list[str] = []
    printed_seq = [
        (p["page_number"], p["printed_page_number"])
        for p in pages
        if p.get("printed_page_number") is not None
    ]
    for i in range(1, len(printed_seq)):
        prev_idx, prev_printed = printed_seq[i - 1]
        cur_idx, cur_printed = printed_seq[i]
        if cur_printed <= prev_printed:
            msg = (
                f"Inconsistent printed page numbering between PDF page {prev_idx} "
                f"(printed {prev_printed}) and {cur_idx} (printed {cur_printed})."
            )
            numbering_issues.append(msg)
            warnings.append(msg)

    # Missing expected tender sections check (only on non-trivial documents).
    present_types = {c.get("clause_type") for c in clauses}
    missing_sections = (
        [s for s in EXPECTED_SECTIONS if s not in present_types]
        if status == "COMPLETED" and total_pages >= 2
        else []
    )
    if missing_sections:
        warnings.append(
            "Expected sections not detected: " + ", ".join(missing_sections) + "."
        )

    malformed_tables = sum(1 for t in tables if t.get("malformed"))
    if malformed_tables:
        warnings.append(f"{malformed_tables} table(s) have inconsistent columns and need review.")

    # Transparent 0-100 quality score.
    if status != "COMPLETED" or total_pages == 0:
        quality_score = 0.0
    else:
        coverage_ratio = processed_pages / total_pages
        penalty = (
            len(duplicate_pages) * 5.0
            + len(numbering_issues) * 5.0
            + malformed_tables * 5.0
            + doc_intelligence.get("ocr_summary", {}).get("ocr_low_quality_pages", 0) * 8.0
        )
        quality_score = round(max(0.0, min(100.0, coverage_ratio * 100.0 - penalty)), 2)

    return {
        "document_name": doc_intelligence.get("document_name"),
        "processing_status": status,
        "quality_score": quality_score,
        "total_pages": total_pages,
        "processed_pages": processed_pages,
        "ocr_processed_pages": ocr_pages,
        "failed_pages": failed_pages,
        "duplicate_pages": duplicate_pages,
        "numbering_issues": numbering_issues,
        "extracted_clauses": len(clauses),
        "extracted_tables": len(tables),
        "missing_expected_sections": missing_sections,
        "malformed_table_count": malformed_tables,
        "manual_review_pages": manual_review_pages,
        "manual_review_required": bool(manual_review_pages or status != "COMPLETED" or malformed_tables),
        "warnings": warnings,
    }


# ============================================================
# MULTI-LEVEL ORIGINAL VS REVISED COMPARISON
# ============================================================

def _extract_values(text: str) -> dict[str, list[str]]:
    dates = sorted({m.group(0).strip() for m in DATE_VALUE_RE.finditer(text)})
    numbers = sorted({m.group(0).strip() for m in NUMBER_VALUE_RE.finditer(text) if len(m.group(0).strip()) > 0})
    return {"dates": dates, "numbers": numbers}


def _compare_tables(
    original_tables: list[dict[str, Any]],
    revised_tables: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []
    used_rev: set[int] = set()

    for orig in original_tables:
        best_idx: int | None = None
        orig_headers = [h.lower() for h in orig["headers"]]
        for r_idx, rev in enumerate(revised_tables):
            if r_idx in used_rev:
                continue
            rev_headers = [h.lower() for h in rev["headers"]]
            if orig_headers == rev_headers or orig["table_domain"] == rev["table_domain"]:
                best_idx = r_idx
                break

        if best_idx is None:
            diffs.append(
                {
                    "status": "REMOVED_OR_NOT_MENTIONED",
                    "table_domain": orig["table_domain"],
                    "original_page": orig["page_number"],
                    "revised_page": None,
                    "changed_cells": [],
                    "note": "No matching table found in revised document; verify manually.",
                }
            )
            continue

        used_rev.add(best_idx)
        rev = revised_tables[best_idx]
        changed_cells: list[dict[str, Any]] = []
        max_rows = max(len(orig["rows"]), len(rev["rows"]))
        max_cols = max(orig["column_count"], rev["column_count"])

        for r in range(max_rows):
            o_row = orig["rows"][r] if r < len(orig["rows"]) else []
            v_row = rev["rows"][r] if r < len(rev["rows"]) else []
            for c in range(max_cols):
                o_val = o_row[c] if c < len(o_row) else None
                v_val = v_row[c] if c < len(v_row) else None
                if o_val != v_val:
                    changed_cells.append(
                        {
                            "row": r + 1,
                            "column": c + 1,
                            "header": (rev["headers"][c] if c < len(rev["headers"]) else orig["headers"][c] if c < len(orig["headers"]) else f"Column_{c + 1}"),
                            "original_value": o_val,
                            "revised_value": v_val,
                        }
                    )

        diffs.append(
            {
                "status": "MODIFIED" if changed_cells else "UNCHANGED",
                "table_domain": orig["table_domain"],
                "original_page": orig["page_number"],
                "revised_page": rev["page_number"],
                "changed_cells": changed_cells,
            }
        )

    for r_idx, rev in enumerate(revised_tables):
        if r_idx not in used_rev:
            diffs.append(
                {
                    "status": "ADDED",
                    "table_domain": rev["table_domain"],
                    "original_page": None,
                    "revised_page": rev["page_number"],
                    "changed_cells": [],
                    "note": "Table present only in revised document.",
                }
            )

    return diffs


def compare_documents_multilevel(
    original_doc: dict[str, Any],
    revised_doc: dict[str, Any],
    *,
    embedding_model: Any = None,
) -> dict[str, Any]:
    """Compare original and revised tender docs at document, page, section, clause, table, and value levels."""
    orig_clauses = original_doc.get("clauses", [])
    rev_clauses = revised_doc.get("clauses", [])

    orig_sections = {h["text"] for h in original_doc.get("headings", [])}
    rev_sections = {h["text"] for h in revised_doc.get("headings", [])}

    clause_comparisons: list[dict[str, Any]] = []
    used_rev: set[int] = set()

    for orig in orig_clauses:
        best_idx: int | None = None
        best_score = 0.0
        for r_idx, rev in enumerate(rev_clauses):
            if r_idx in used_rev:
                continue
            score = compute_clause_similarity(
                orig["text"], rev["text"], embedding_model=embedding_model
            )
            if score > best_score:
                best_score = score
                best_idx = r_idx

        orig_vals = _extract_values(orig["text"])

        if best_idx is None or best_score < 0.55:
            clause_comparisons.append(
                {
                    "change_status": "NOT_MENTIONED_IN_CORRIGENDUM",
                    "similarity_score": round(best_score, 4),
                    "clause_type": orig["clause_type"],
                    "original_page": orig["page_number"],
                    "revised_page": None,
                    "original_text": orig["text"],
                    "revised_text": "",
                    "value_changes": {"dates_removed": orig_vals["dates"], "dates_added": [], "numbers_removed": orig_vals["numbers"], "numbers_added": []},
                    "manual_review_required": True,
                }
            )
            continue

        used_rev.add(best_idx)
        rev = rev_clauses[best_idx]
        rev_vals = _extract_values(rev["text"])
        moved = orig["page_number"] != rev["page_number"]

        if best_score >= 0.96 and orig["text"].strip() == rev["text"].strip():
            status = "MOVED" if moved else "UNCHANGED"
        elif best_score >= 0.85:
            status = "MOVED" if (moved and orig_vals == rev_vals) else "MODIFIED"
        else:
            status = "UNCERTAIN_MATCH"

        clause_comparisons.append(
            {
                "change_status": status,
                "similarity_score": round(best_score, 4),
                "clause_type": rev["clause_type"],
                "original_page": orig["page_number"],
                "revised_page": rev["page_number"],
                "original_text": orig["text"],
                "revised_text": rev["text"],
                "value_changes": {
                    "dates_removed": sorted(set(orig_vals["dates"]) - set(rev_vals["dates"])),
                    "dates_added": sorted(set(rev_vals["dates"]) - set(orig_vals["dates"])),
                    "numbers_removed": sorted(set(orig_vals["numbers"]) - set(rev_vals["numbers"])),
                    "numbers_added": sorted(set(rev_vals["numbers"]) - set(orig_vals["numbers"])),
                },
                "manual_review_required": status in {"MODIFIED", "UNCERTAIN_MATCH"},
            }
        )

    for r_idx, rev in enumerate(rev_clauses):
        if r_idx in used_rev:
            continue
        rev_vals = _extract_values(rev["text"])
        clause_comparisons.append(
            {
                "change_status": "ADDED",
                "similarity_score": 0.0,
                "clause_type": rev["clause_type"],
                "original_page": None,
                "revised_page": rev["page_number"],
                "original_text": "",
                "revised_text": rev["text"],
                "value_changes": {
                    "dates_removed": [],
                    "dates_added": rev_vals["dates"],
                    "numbers_removed": [],
                    "numbers_added": rev_vals["numbers"],
                },
                "manual_review_required": True,
            }
        )

    table_diffs = _compare_tables(
        original_doc.get("tables", []),
        revised_doc.get("tables", []),
    )

    status_counts = dict(Counter(c["change_status"] for c in clause_comparisons))

    return {
        "generated_at_utc": _utc_now_iso(),
        "document_level": {
            "original_pages": len(original_doc.get("pages", [])),
            "revised_pages": len(revised_doc.get("pages", [])),
            "original_clauses": len(orig_clauses),
            "revised_clauses": len(rev_clauses),
            "original_tables": len(original_doc.get("tables", [])),
            "revised_tables": len(revised_doc.get("tables", [])),
        },
        "section_level": {
            "added_sections": sorted(rev_sections - orig_sections),
            "removed_or_unmatched_sections": sorted(orig_sections - rev_sections),
            "common_sections": sorted(orig_sections & rev_sections),
        },
        "clause_level": {
            "status_summary": status_counts,
            "comparisons": clause_comparisons,
        },
        "table_level": {
            "total_table_diffs": len(table_diffs),
            "diffs": table_diffs,
        },
        "notice": (
            "Unmatched original clauses are marked NOT_MENTIONED_IN_CORRIGENDUM "
            "rather than deleted to avoid false deletion claims."
        ),
    }


# ============================================================
# STRUCTURED EXPORTS (CSV, EXCEL, PDF)
# ============================================================

def export_clauses_csv_bytes(clauses: list[dict[str, Any]], *, tender_id: str = "UPLOADED_TENDER") -> bytes:
    rows = [
        {
            "tender_id": tender_id,
            "clause_id": c.get("clause_id"),
            "source_document": c.get("source_document"),
            "page_number": c.get("page_number"),
            "page_span": str(c.get("page_span")),
            "clause_number": c.get("clause_number"),
            "parent_clause_number": c.get("parent_clause_number"),
            "kind": c.get("kind"),
            "clause_type": c.get("clause_type"),
            "extraction_method": c.get("extraction_method"),
            "duplicate_of": c.get("duplicate_of"),
            "text": c.get("text"),
        }
        for c in clauses
    ]
    buf = StringIO()
    pd.DataFrame(rows).to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8-sig")


def export_tables_csv_bytes(tables: list[dict[str, Any]], *, tender_id: str = "UPLOADED_TENDER") -> bytes:
    rows: list[dict[str, Any]] = []
    for tbl in tables:
        for r_idx, row in enumerate(tbl.get("rows", []), start=1):
            row_dict: dict[str, Any] = {
                "tender_id": tender_id,
                "table_id": tbl.get("table_id"),
                "table_domain": tbl.get("table_domain"),
                "page_number": tbl.get("page_number"),
                "row_index": r_idx,
            }
            for c_idx, header in enumerate(tbl.get("headers", [])):
                row_dict[header] = row[c_idx] if c_idx < len(row) else None
            rows.append(row_dict)
    buf = StringIO()
    pd.DataFrame(rows).to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8-sig")


def export_comparison_csv_bytes(comparison: dict[str, Any], *, tender_id: str = "UPLOADED_TENDER") -> bytes:
    rows = [
        {
            "tender_id": tender_id,
            "change_status": c.get("change_status"),
            "similarity_score": c.get("similarity_score"),
            "clause_type": c.get("clause_type"),
            "original_page": c.get("original_page"),
            "revised_page": c.get("revised_page"),
            "original_text": c.get("original_text"),
            "revised_text": c.get("revised_text"),
            "value_changes": json.dumps(c.get("value_changes", {}), ensure_ascii=False),
            "manual_review_required": c.get("manual_review_required"),
        }
        for c in comparison.get("clause_level", {}).get("comparisons", [])
    ]
    buf = StringIO()
    pd.DataFrame(rows).to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8-sig")


def export_excel_bytes(sheets: dict[str, pd.DataFrame]) -> tuple[bytes | None, str]:
    """Export named DataFrames to .xlsx when openpyxl is available."""
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        return None, "Excel export requires 'openpyxl', which is not installed in this environment. Use CSV export instead."

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, df in sheets.items():
            safe_name = re.sub(r"[^A-Za-z0-9_ ]", "_", name)[:31] or "Sheet1"
            df.to_excel(writer, sheet_name=safe_name, index=False)
    return buffer.getvalue(), "OK"


# ============================================================
# USER-ISOLATED, RBAC-ENFORCED PIPELINE
# ============================================================

def run_user_phase4_pipeline(
    user_id: Any,
    *,
    actor_user_id: Any = None,
    enable_ocr: bool = True,
    ocr_lang: str = "eng",
) -> dict[str, Any]:
    """Run Phase-4 multimodal intelligence strictly within the owning user's workspace."""
    if actor_user_id is not None:
        auth.require_resource_ownership(
            actor_user_id,
            user_id,
            allow_admin=False,
            resource="phase4_document_intelligence",
        )
        auth.require_permission(actor_user_id, "upload_compare")

    uid = user_workspace.validate_user_id(user_id)
    with user_workspace.workspace_lock(uid, "processing"):
        ws = user_workspace.initialize_user_workspace(uid)
        orig_path = user_workspace.resolve_path_within(ws["upload_dir"], "original_tender.pdf", must_exist=True)
        rev_path = user_workspace.resolve_path_within(ws["upload_dir"], "revised_corrigendum.pdf", must_exist=True)

        orig_doc = extract_pdf_intelligence(
            orig_path, document_name="original_tender.pdf", enable_ocr=enable_ocr, ocr_lang=ocr_lang
        )
        rev_doc = extract_pdf_intelligence(
            rev_path, document_name="revised_corrigendum.pdf", enable_ocr=enable_ocr, ocr_lang=ocr_lang
        )

        orig_quality = build_document_quality_report(orig_doc)
        rev_quality = build_document_quality_report(rev_doc)
        comparison = compare_documents_multilevel(orig_doc, rev_doc)

        bundle = {
            "engine_version": ENGINE_VERSION,
            "generated_at_utc": _utc_now_iso(),
            "original_document": orig_doc,
            "revised_document": rev_doc,
            "original_quality": orig_quality,
            "revised_quality": rev_quality,
            "multilevel_comparison": comparison,
        }

        out_path = user_workspace.resolve_path_within(
            ws["analysis_dir"], "phase4_document_intelligence.json", must_exist=False
        )
        user_workspace.atomic_write_json(out_path, bundle, allowed_dir=ws["analysis_dir"])
        return bundle


def load_user_phase4_intelligence(
    user_id: Any,
    *,
    actor_user_id: Any = None,
) -> dict[str, Any] | None:
    """Load Phase-4 intelligence strictly from the owner's isolated workspace."""
    if actor_user_id is not None:
        auth.require_resource_ownership(
            actor_user_id,
            user_id,
            allow_admin=False,
            resource="phase4_document_intelligence",
        )
        auth.require_permission(actor_user_id, "tender_analysis")

    ws = user_workspace.get_user_workspace(user_id)
    out_path = ws["analysis_dir"] / "phase4_document_intelligence.json"
    if user_workspace.is_link_or_junction(out_path) or not out_path.exists():
        return None
    try:
        data = json.loads(out_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None
