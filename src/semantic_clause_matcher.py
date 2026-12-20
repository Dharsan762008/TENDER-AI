
from pathlib import Path
import json
import csv
import re
import sys

try:
    from sentence_transformers import SentenceTransformer, util
except ImportError:
    print("ERROR: sentence-transformers is not installed.")
    print("Run: pip install sentence-transformers")
    sys.exit(1)


# ============================================================
# PROJECT SETTINGS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent

CLAUSE_DIR = BASE_DIR / "data" / "processed" / "clauses"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "changes"

JSON_OUTPUT = OUTPUT_DIR / "semantic_clause_matches.json"
CSV_OUTPUT = OUTPUT_DIR / "semantic_clause_matches.csv"

MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

TOP_K = 3


# ============================================================
# FIELD DEFINITIONS
# ============================================================

FIELD_PATTERNS = {
    "PRE_BID_DATE": [
        r"pre[\s-]*bid.{0,100}(date|time)",
        r"(date|time).{0,100}pre[\s-]*bid"
    ],

    "PRE_BID_VENUE": [
    r"pre[\s-]*bid\s+venue",
    r"pre[\s-]*bid.{0,100}(venue|location|place)",
    r"(venue|location).{0,100}pre[\s-]*bid"
],

    "BID_END_DATE": [
        r"bid\s*end.{0,60}(date|time)",
        r"submission.{0,60}(date|time)"
    ],

    "BID_OPENING_DATE": [
        r"bid\s*opening.{0,60}(date|time)",
        r"opening.{0,60}(date|time)"
    ],

    "EMD": [
        r"earnest\s*money",
        r"\bemd\b"
    ],

    "TURNOVER": [
        r"turnover",
        r"annual\s+average"
    ],

    "ELIGIBILITY": [
    r"eligibility",
    r"eligible\s+bidder",
    r"qualification\s+criteria",
    r"years?\s+of\s+experience",
    r"minimum\s+experience",
    r"prior\s+experience",
    r"work\s+experience",
    r"technical\s+and\s+financial\s+capacity"
],

    "TECHNICAL_SPECIFICATION": [
        r"technical\s+specification",
        r"technical\s+requirement"
    ],

    "DELIVERY_PERIOD": [
        r"delivery\s+period",
        r"delivery\s+schedule"
    ],

    "WARRANTY": [
        r"warranty",
        r"guarantee\s+period"
    ],

    "QUANTITY": [
        r"total\s+quantity",
        r"required\s+quantity"
    ],

    "PAYMENT_TERMS": [
        r"payment\s+terms",
        r"payment\s+schedule"
    ],

    "PERFORMANCE_SECURITY": [
        r"performance\s+security",
        r"performance\s+guarantee"
    ],

    "DOCUMENT_REQUIREMENTS": [
    r"required\s+documents",
    r"documentary\s+evidence",
    r"documents\s+to\s+be\s+submitted",
    r"supporting\s+documents",
    r"pan\s+card",
    r"gst\s+certificate",
    r"gstin",
    r"registration\s+certificate",
    r"experience\s+certificate",
    r"upload\s+.*documents"
]
}


# ============================================================
# LOAD AND CLEAN
# ============================================================

def load_clauses(file_path):

    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def clean_text(text):

    text = str(text)

    text = re.sub(r"\s+", " ", text)

    text = re.sub(
        r"Powered by TCPDF|www\.tcpdf\.org",
        "",
        text,
        flags=re.IGNORECASE
    )

    text = re.sub(r"\b\d+\s*/\s*\d+\b$", "", text)

    return text.strip()


def is_metadata_only(text):

    text_lower = text.lower()

    if "bid corrigendum" in text_lower:
        return True

    if "powered by tcpdf" in text_lower:
        return True

    if "bid number:" in text_lower and len(text) < 150:
        return True

    return False


# ============================================================
# FIELD DETECTION
# ============================================================

def detect_fields(text):

    text_lower = clean_text(text).lower()

    detected = []

    for field, patterns in FIELD_PATTERNS.items():

        for pattern in patterns:

            if re.search(pattern, text_lower):

                detected.append(field)
                break

    return detected


def get_field_overlap(original_fields, revised_fields):

    return sorted(
        set(original_fields).intersection(set(revised_fields))
    )


# ============================================================
# CATEGORY CORRECTION
# ============================================================


def get_correct_category(fields, fallback="General"):

    fields = set(fields)

    # 1. Deadline
    if fields & {
        "PRE_BID_DATE",
        "BID_END_DATE",
        "BID_OPENING_DATE"
    }:
        return "Deadline"

    # 2. Financial
    if fields & {
        "EMD",
        "TURNOVER",
        "PERFORMANCE_SECURITY",
        "PAYMENT_TERMS"
    }:
        return "Financial"

    # 3. Eligibility
    if "ELIGIBILITY" in fields:
        return "Eligibility"

    # 4. Technical
    if fields & {
        "TECHNICAL_SPECIFICATION",
        "DELIVERY_PERIOD",
        "WARRANTY",
        "QUANTITY"
    }:
        return "Technical"

    # 5. Documentation
    if "DOCUMENT_REQUIREMENTS" in fields:
        return "Documentation"

    # Other content
    return fallback


# ============================================================
# PRE-BID EVIDENCE EXTRACTION
# ============================================================





def extract_prebid_evidence(text):
    text = clean_text(text)

    heading = re.search(
        r"pre\s*bid\s*detail",
        text,
        flags=re.IGNORECASE
    )

    if not heading:
        return ""

    section = text[heading.start():]

    date_pattern = (
        r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}"
        r"(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?"
    )

    date_match = re.search(date_pattern, section)

    if not date_match:
        return section[:400].strip()

    # Keep the Pre-Bid heading, date and venue.
    end = len(section)

    # The original tender's product title starts here.
    product_title = re.search(
        r"\bSupply\s+Of\b",
        section[date_match.end():],
        flags=re.IGNORECASE
    )

    if product_title:
        end = date_match.end() + product_title.start()

    # Avoid including unrelated later sections.
    other_section = re.search(
        r"\bTechnical\s+Specifications?\b|\bBOQ\s+Detail\b",
        section[date_match.end():],
        flags=re.IGNORECASE
    )

    if other_section:
        end = min(
            end,
            date_match.end() + other_section.start()
        )

    return section[:end].strip()[:700]



def extract_field_evidence(text, fields):

    text = clean_text(text)

    if not fields:
        return text[:500]

    # Special handling for pre-bid information.
    if (
        "PRE_BID_DATE" in fields
        or "PRE_BID_VENUE" in fields
    ):

        evidence = extract_prebid_evidence(text)

        if evidence:
            return evidence

    # General evidence extraction for other fields.
    evidence_parts = []

    for field in fields:

        patterns = FIELD_PATTERNS.get(field, [])

        for pattern in patterns:

            match = re.search(
                pattern,
                text,
                flags=re.IGNORECASE
            )

            if match:

                start = max(0, match.start() - 80)
                end = min(len(text), match.end() + 220)

                snippet = text[start:end].strip()

                if snippet and snippet not in evidence_parts:
                    evidence_parts.append(snippet)

                break

    if not evidence_parts:
        return text[:500]

    return " ... ".join(evidence_parts)[:1000]


# ============================================================
# DATE AND AMOUNT EXTRACTION
# ============================================================

def extract_dates(text):

    pattern = (
        r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}"
        r"(?:\s+(?:At\s+)?\d{1,2}:\d{2}"
        r"(?::\d{2})?\s*(?:AM|PM)?)?"
    )

    return list(dict.fromkeys(
        re.findall(pattern, text, flags=re.IGNORECASE)
    ))


def extract_amounts(text):

    pattern = (
        r"(?:Rs\.?|INR|₹)\s*[\d,]+(?:\.\d+)?"
        r"|\b\d+(?:\.\d+)?\s*(?:Lakh|Lakhs|Crore|Crores)\b"
    )

    return list(dict.fromkeys(
        re.findall(pattern, text, flags=re.IGNORECASE)
    ))


def split_primary_and_additional_dates(dates):

    if not dates:
        return None, []

    primary = dates[0]
    additional = dates[1:]

    return primary, additional


# ============================================================
# SEMANTIC SIMILARITY
# ============================================================

def get_similarity(model, revised_texts, original_texts):

    revised_embeddings = model.encode(
        revised_texts,
        convert_to_tensor=True,
        normalize_embeddings=True,
        show_progress_bar=False
    )

    original_embeddings = model.encode(
        original_texts,
        convert_to_tensor=True,
        normalize_embeddings=True,
        show_progress_bar=False
    )

    return util.cos_sim(
        revised_embeddings,
        original_embeddings
    )


# ============================================================
# HYBRID MATCHING
# ============================================================

def match_document(
    model,
    tender_id,
    original_clauses,
    revised_clauses
):

    original_items = []
    revised_items = []

    # Prepare original paragraphs.
    for index, clause in enumerate(original_clauses):

        text = clean_text(clause.get("text", ""))

        if len(text) < 25:
            continue

        fields = detect_fields(text)

        original_items.append({
            "index": index,
            "page": clause.get("page"),
            "source_category": clause.get("category", "General"),
            "category": get_correct_category(
                fields,
                clause.get("category", "General")
            ),
            "text": text,
            "fields": fields
        })

    # Prepare revised paragraphs.
    for index, clause in enumerate(revised_clauses):

        text = clean_text(clause.get("text", ""))

        if len(text) < 25:
            continue

        if is_metadata_only(text):
            continue

        fields = detect_fields(text)

        revised_items.append({
            "index": index,
            "page": clause.get("page"),
            "source_category": clause.get("category", "General"),
            "category": get_correct_category(
                fields,
                clause.get("category", "General")
            ),
            "text": text,
            "fields": fields
        })

    if not original_items or not revised_items:
        return []

    original_texts = [
        item["text"] for item in original_items
    ]

    revised_texts = [
        item["text"] for item in revised_items
    ]

    print("Generating semantic embeddings...")

    similarity_matrix = get_similarity(
        model,
        revised_texts,
        original_texts
    )

    results = []

    for revised_position, revised in enumerate(revised_items):

        semantic_scores = similarity_matrix[revised_position]

        candidates = []

        for original_position, original in enumerate(original_items):

            semantic_score = float(
                semantic_scores[original_position].item()
            )

            common_fields = get_field_overlap(
                original["fields"],
                revised["fields"]
            )

            field_overlap = len(common_fields)

            field_match_ratio = (
                field_overlap / len(revised["fields"])
                if revised["fields"]
                else 0
            )

            # Candidate ranking only; not a probability.
            ranking_score = (
                field_overlap * 10
                + field_match_ratio * 5
                + semantic_score
            )

            original_evidence = extract_field_evidence(
                original["text"],
                common_fields
            )

            candidates.append({

                "original_clause_index": original["index"],
                "original_page": original["page"],

                "original_category": original["category"],
                "original_source_category": original["source_category"],

                "semantic_similarity": round(semantic_score, 4),

                "field_overlap_count": field_overlap,
                "matched_fields": common_fields,
                "original_fields": original["fields"],

                "ranking_score": round(ranking_score, 4),

                "original_text": original["text"],
                "field_evidence": original_evidence
            })

        candidates.sort(
            key=lambda item: (
                item["field_overlap_count"],
                item["ranking_score"],
                item["semantic_similarity"]
            ),
            reverse=True
        )

        top_candidates = candidates[:TOP_K]
        best = top_candidates[0]

        if best["field_overlap_count"] > 0:
            matching_method = "FIELD_AND_SEMANTIC"
            field_status = "MATCHED_FIELDS"
        else:
            matching_method = "SEMANTIC_ONLY"
            field_status = "NO_FIELD_MATCH"

        semantic_score = best["semantic_similarity"]

        if semantic_score >= 0.60:
            semantic_confidence = "HIGH"
        elif semantic_score >= 0.40:
            semantic_confidence = "MEDIUM"
        else:
            semantic_confidence = "LOW"

        revised_evidence = extract_field_evidence(
            revised["text"],
            revised["fields"]
        )

        original_evidence = best["field_evidence"]

        revised_dates = extract_dates(revised_evidence)
        original_dates = extract_dates(original_evidence)

        revised_primary_date, revised_additional_dates = (
            split_primary_and_additional_dates(revised_dates)
        )

        original_primary_date, original_additional_dates = (
            split_primary_and_additional_dates(original_dates)
        )

        # Any additional date needs manual review.
        additional_date_review = bool(
            revised_additional_dates or original_additional_dates
        )

        results.append({

            "tender_id": tender_id,

            "revised_clause_index": revised["index"],
            "revised_page": revised["page"],

            "revised_category": revised["category"],
            "revised_source_category": revised["source_category"],

            "revised_fields": revised["fields"],
            "revised_text": revised["text"],

            "revised_field_evidence": revised_evidence,

            "best_original_clause_index": best[
                "original_clause_index"
            ],

            "best_original_page": best["original_page"],

            "best_original_category": best["original_category"],
            "best_original_source_category": best[
                "original_source_category"
            ],

            "best_original_fields": best["original_fields"],
            "matched_fields": best["matched_fields"],

            "best_match_score": best["semantic_similarity"],
            "semantic_confidence": semantic_confidence,

            "field_match_status": field_status,
            "matching_method": matching_method,

            "best_original_text": best["original_text"],
            "best_original_field_evidence": original_evidence,

            "revised_dates_found": revised_dates,
            "original_dates_found": original_dates,

            "revised_primary_date": revised_primary_date,
            "original_primary_date": original_primary_date,

            "revised_additional_dates": revised_additional_dates,
            "original_additional_dates": original_additional_dates,

            "additional_date_review_required": additional_date_review,

            "revised_amounts_found": extract_amounts(revised_evidence),
            "original_amounts_found": extract_amounts(original_evidence),

            "top_candidates": top_candidates,

            "review_status": "REQUIRES_MANUAL_VERIFICATION",

            "automatic_change_decision": "NOT_DECIDED"
        })

    return results


# ============================================================
# PROCESS ALL TENDERS
# ============================================================

def process_tenders():

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 65)
    print("TENDER AI - IMPROVED HYBRID MATCHING")
    print("=" * 65)

    print("\nLoading multilingual sentence transformer...")

    model = SentenceTransformer(MODEL_NAME)

    print("Model loaded successfully.")

    original_files = sorted(
        CLAUSE_DIR.glob("*_original_clauses.json")
    )

    all_results = []
    processed_tenders = 0

    for original_file in original_files:

        tender_id = original_file.name.replace(
            "_original_clauses.json", ""
        )

        revised_file = CLAUSE_DIR / (
            f"{tender_id}_revised_clauses.json"
        )

        if not revised_file.exists():
            print(f"\nSkipping {tender_id}: revised file missing.")
            continue

        print("\n" + "-" * 65)
        print(f"Processing: {tender_id}")

        original_clauses = load_clauses(original_file)
        revised_clauses = load_clauses(revised_file)

        print(f"Original paragraphs: {len(original_clauses)}")
        print(f"Corrigendum paragraphs: {len(revised_clauses)}")

        results = match_document(
            model,
            tender_id,
            original_clauses,
            revised_clauses
        )

        all_results.extend(results)
        processed_tenders += 1

        print(f"Matches generated: {len(results)}")

        for result in results:

            print("\nRevised category:")
            print(result["revised_category"])

            print("Revised fields:")
            print(result["revised_fields"])

            print("Matched original fields:")
            print(result["matched_fields"])

            print("Original category:")
            print(result["best_original_category"])

            print("Original page:")
            print(result["best_original_page"])

            print("Original primary date:")
            print(result["original_primary_date"])

            print("Revised primary date:")
            print(result["revised_primary_date"])

            print("Additional original dates:")
            print(result["original_additional_dates"])

            print("Additional date review required:")
            print(result["additional_date_review_required"])

            print("Focused original evidence:")
            print(result["best_original_field_evidence"][:500])

    # ========================================================
    # SAVE JSON
    # ========================================================

    with open(JSON_OUTPUT, "w", encoding="utf-8") as file:

        json.dump(
            all_results,
            file,
            indent=4,
            ensure_ascii=False
        )

    # ========================================================
    # SAVE CSV
    # ========================================================

    csv_fields = [
        "tender_id",
        "revised_page",
        "revised_category",
        "revised_fields",
        "revised_field_evidence",
        "best_original_page",
        "best_original_category",
        "best_original_fields",
        "matched_fields",
        "best_match_score",
        "semantic_confidence",
        "field_match_status",
        "matching_method",
        "best_original_field_evidence",
        "revised_dates_found",
        "original_dates_found",
        "revised_primary_date",
        "original_primary_date",
        "revised_additional_dates",
        "original_additional_dates",
        "additional_date_review_required",
        "revised_amounts_found",
        "original_amounts_found",
        "review_status",
        "automatic_change_decision"
    ]

    with open(
        CSV_OUTPUT,
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=csv_fields
        )

        writer.writeheader()

        for result in all_results:

            row = {}

            for field in csv_fields:

                value = result.get(field)

                if isinstance(value, list):
                    value = " | ".join(map(str, value))

                row[field] = value

            writer.writerow(row)

    # ========================================================
    # SUMMARY
    # ========================================================

    field_matches = sum(
        1 for item in all_results
        if item["field_match_status"] == "MATCHED_FIELDS"
    )

    semantic_only = sum(
        1 for item in all_results
        if item["field_match_status"] == "NO_FIELD_MATCH"
    )

    additional_reviews = sum(
        1 for item in all_results
        if item["additional_date_review_required"]
    )

    print("\n" + "=" * 65)
    print("IMPROVED HYBRID MATCHING SUMMARY")
    print("=" * 65)

    print(f"Tenders processed: {processed_tenders}")
    print(f"Total matches: {len(all_results)}")
    print(f"Field-based matches: {field_matches}")
    print(f"Semantic-only matches: {semantic_only}")
    print(f"Additional date reviews: {additional_reviews}")

    print("\nSaved JSON:", JSON_OUTPUT)
    print("Saved CSV:", CSV_OUTPUT)

    print("\nIMPORTANT:")
    print("Categories are derived from detected fields.")
    print("Focused evidence is extracted for matched fields.")
    print("Additional date references are preserved.")
    print("All matches require manual verification.")
    print("No automatic change or deletion decisions are made.")

    print("\nImproved hybrid matching completed!")


if __name__ == "__main__":
    process_tenders()
