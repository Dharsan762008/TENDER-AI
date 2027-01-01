# TENDER AI — Phase-4 Advanced Document Intelligence & Multimodal Processing

## 1. Architecture

Phase-4 introduces `src/phase4_document_intelligence.py` and integrates
document intelligence summaries and exports into **Upload & Compare** and
**Tender Analysis** in `app.py`.

All document processing stays strictly inside the authenticated user's isolated
workspace (`data/users/<id>/`) and enforces Phase-2 ownership and RBAC checks.

## 2. PDF Processing Capabilities
- Page-by-page extraction via PyMuPDF preserving 1-based `page_number`.
- Metadata extraction (`title`, `author`, `subject`, `page_count`, `encrypted`,
  `file_size_bytes`, `file_sha256`).
- Repeated header/footer detection across ≥ 2 pages.
- Consecutive intra-page block deduplication.
- Multi-page clause continuation reconstruction with `page_span`.
- Safe handling of empty (0-byte), 0-page, oversized, encrypted, symlinked, and
  corrupted PDFs.

## 3. OCR Pipeline
- Automatic scanned-page detection (`char_count < 30` and `image_count > 0`).
- Image preprocessing using **Pillow + NumPy**:
  - Grayscale conversion
  - Median filter noise reduction
  - Projection-profile deskew estimation/correction
  - Otsu adaptive binarization thresholding
- Confidence-based quality scoring via `pytesseract.image_to_data` when the
  Tesseract executable and requested language pack are installed.
- Flags low-confidence (`< 60%`) or empty OCR results with
  `manual_review_required = True`.
- Never fabricates unreadable text; reports `TESSERACT_UNAVAILABLE` or
  `LANGUAGE_UNAVAILABLE` cleanly.

## 4. Table Extraction
- Uses PyMuPDF `page.find_tables()` when available.
- Classifies tables into tender domains (`FINANCIAL_QUALIFICATION`,
  `EMD_AND_FEES`, `TECHNICAL_SPECIFICATION`, `ELIGIBILITY_CRITERIA`,
  `ITEM_SCHEDULE`, `TIMELINE`, `EVALUATION_CRITERIA`, `GENERAL_TABLE`).
- Preserves headers, rows, columns, and missing cells (`None`, never fabricated).
- Detects suspected merged cells and malformed rows.
- Reconstructs multi-page tables across consecutive pages with matching headers.

## 5. Clause Intelligence
- Extracts main clauses, subclauses, and bullet-point requirements.
- Reconstructs clause numbering (`1`, `1.2`, `1.2(a)`), `parent_clause_number`,
  and `depth`.
- Classifies into: Financial Condition, Technical Specification, Eligibility
  Requirement, Documentation Requirement, Submission Instruction, Contract
  Condition, General Requirement.
- Flags exact duplicate clauses (`duplicate_of`).
- Similarity matching via `rapidfuzz` with optional `SentenceTransformer` model
  injection.

## 6. Multimodal Processing Limitations
- No vision-LLM is configured; extraction is strictly deterministic (PyMuPDF +
  Pillow/NumPy preprocessing + optional Tesseract OCR).
- Unreadable content is flagged for manual review rather than fabricated.
- In `.venv314`, `cv2` and `openpyxl` are not installed, and the Tesseract
  executable is not installed on PATH.

## 7. Multi-Level Document Comparison
Compares original and revised documents across:
1. Document level (pages, clauses, tables)
2. Page level
3. Section / Heading level
4. Clause level (`ADDED`, `MODIFIED`, `MOVED`, `UNCHANGED`, `UNCERTAIN_MATCH`,
   `NOT_MENTIONED_IN_CORRIGENDUM`)
5. Table level (cell-by-cell diffs)
6. Individual value level (extracted dates and numeric/currency changes)

Unmatched original clauses are marked `NOT_MENTIONED_IN_CORRIGENDUM` rather than
deleted to avoid false deletion claims.

## 8. Document Quality & Validation
`build_document_quality_report()` computes a transparent 0–100 `quality_score`
and reports total/processed/OCR/failed pages, duplicate pages, printed page
numbering inconsistencies, malformed tables, missing expected sections, and
pages requiring manual review.

## 9. Structured Exports
- **CSV exports** (always available): extracted clauses, extracted tables,
  multi-level comparison (preserving `tender_id`, `page_number`, and source
  references).
- **JSON export**: document quality report.
- **Excel export (`.xlsx`)**: supported via `export_excel_bytes()` when
  `openpyxl` is installed; returns a clear unavailable message otherwise.

## 10. Security Architecture
- `run_user_phase4_pipeline()` and `load_user_phase4_intelligence()` enforce
  `require_resource_ownership()` and `require_permission()`.
- Uses `workspace_lock(uid, "processing")`, `resolve_path_within()`, and
  `atomic_write_json()`.
- Rejects symbolic links/junctions and never touches another user's workspace.

## 11. Test Results
Run using `.\.venv314\Scripts\python.exe`:
- `test_phase4_document_intelligence.py`
- `test_phase1_security_isolation.py`
- `test_phase2_rbac_security.py`
- `test_phase3_ai_intelligence.py`

*(Exact counts recorded in the final validation report.)*
