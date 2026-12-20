
from pathlib import Path
import json
import csv
import re
import sys

import numpy as np
from sentence_transformers import SentenceTransformer

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "src"))

from semantic_clause_matcher import (
    MODEL_NAME,
    load_clauses,
    detect_fields,
    extract_prebid_evidence,
    get_correct_category
)

UPLOAD_DIR = BASE_DIR / "data" / "processed" / "uploads"
CLAUSE_DIR = UPLOAD_DIR / "clauses"
OUTPUT_DIR = UPLOAD_DIR / "analysis"

ORIGINAL_FILE = CLAUSE_DIR / "original_tender_clauses.json"
REVISED_FILE = CLAUSE_DIR / "revised_corrigendum_clauses.json"

# Matching thresholds
MIN_FIELD_MATCH_SCORE = 0.55
MIN_SEMANTIC_ONLY_SCORE = 0.62
MIN_FIELD_SEMANTIC_SCORE = 0.25
UNCHANGED_SCORE = 0.93
AMBIGUITY_MARGIN = 0.04

ADDITION_PATTERN = re.compile(
    r"\b(added|newly added|inserted|introduced|"
    r"additional requirement|following clause is added)\b",
    re.IGNORECASE
)

REMOVAL_PATTERN = re.compile(
    r"\b(deleted|removed|withdrawn|cancelled|canceled|"
    r"shall not apply|no longer applicable|stands deleted|"
    r"hereby deleted|is deleted|are deleted|"
    r"shall stand deleted|omitted)\b",
    re.IGNORECASE
)

CLAUSE_REFERENCE_PATTERN = re.compile(
    r"\b(?:clause|section|paragraph|para|item)"
    r"\s*(?:no\.?\s*)?"
    r"(\d+(?:\.\d+)*(?:\([a-zA-Z0-9]+\))*)",
    re.IGNORECASE
)

QUOTED_TEXT_PATTERN = re.compile(
    r'["“](.{8,300}?)["”]'
)

METADATA_PATTERN = re.compile(
    r"^(bid number|dated|bid corrigendum|"
    r"bid document|gem/\d{4}/b/)",
    re.IGNORECASE
)

SUBSTANTIVE_PATTERN = re.compile(
    r"\b(pre.bid|eligibility|turnover|emd|"
    r"bid end|bid opening|technical specification|"
    r"quantity|payment|delivery|warranty|"
    r"performance security|requirement|"
    r"certificate|venue|deadline)\b",
    re.IGNORECASE
)


def get_text(clause):
    return str(clause.get("text", "")).strip()


def get_page(clause):
    return clause.get("page", "UNKNOWN")


def get_fields(text):
    try:
        return list(set(detect_fields(text)))
    except Exception:
        return []

def get_matching_text(text, fields):
    """
    Extract focused evidence for matching.
    Keep full source text separately for reporting.
    """

    if (
        "PRE_BID_DATE" in fields
        or "PRE_BID_VENUE" in fields
    ):
        evidence = extract_prebid_evidence(text)

        if evidence:
            return evidence

    return text

def extract_clause_references(text):
    return set(
        match.group(1).lower()
        for match in CLAUSE_REFERENCE_PATTERN.finditer(text)
    )


def find_deletion_target(revised_text, original_clauses, used_original):
    """
    Identify an original clause using an explicit clause reference
    or quoted original wording.

    Return a target only when exactly one original clause matches.
    """

    if not REMOVAL_PATTERN.search(revised_text):
        return None

    references = extract_clause_references(revised_text)

    quoted_phrases = [
        phrase.strip().lower()
        for phrase in QUOTED_TEXT_PATTERN.findall(revised_text)
    ]

    matches = []

    for position, (original_index, original) in enumerate(original_clauses):

        if position in used_original:
            continue

        original_text = get_text(original)
        original_refs = extract_clause_references(original_text)

        reference_match = (
            bool(references)
            and bool(references.intersection(original_refs))
        )

        quote_match = any(
            phrase in original_text.lower()
            for phrase in quoted_phrases
        )

        if reference_match or quote_match:
            matches.append((position, original_index, original))

    if len(matches) == 1:
        return matches[0]

    return None


def is_metadata(text):
    """
    Identify document headers, corrigendum identifiers,
    and PDF-generated footer text.
    Preserve genuine tender requirements.
    """

    cleaned = re.sub(r"\s+", " ", text).strip()

    if not cleaned:
        return True

    # Preserve genuine pre-bid venue instructions
    if re.match(
        r"pre[\s-]*bid\s+venue\s*:",
        cleaned,
        re.IGNORECASE
    ):
        return False

    # PDF-generated footer text
    if re.search(
        r"this bid is also governed by the general terms and conditions",
        cleaned,
        re.IGNORECASE
    ):
        return True

    if re.search(
        r"powered by TCPDF|www\.tcpdf\.org",
        cleaned,
        re.IGNORECASE
    ):
        return True

    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]

    if len(cleaned) < 130:
        if any(METADATA_PATTERN.search(line) for line in lines):
            return True

        if re.search(
            r"corrigendum|gem/\d{4}/b/",
            cleaned,
            re.IGNORECASE
        ):
            return True

    return False


def field_scores(original_fields, revised_fields):

    original_set = set(original_fields)
    revised_set = set(revised_fields)

    if not original_set or not revised_set:
        return 0.0, 0.0

    common = original_set.intersection(revised_set)

    # How much of the revised clause is represented
    # in the original clause?
    revised_coverage = len(common) / len(revised_set)

    # Jaccard overlap
    union = original_set.union(revised_set)
    jaccard = len(common) / len(union)

    return revised_coverage, jaccard


def make_record(status, original, revised, score, reason):

    return {
        "change_status": status,
        "change_category": get_correct_category(
    (get_fields(get_text(original)) if original else [])
    or (get_fields(get_text(revised)) if revised else [])
),

        "original_page": get_page(original) if original else None,
        "revised_page": get_page(revised) if revised else None,

        "original_text": get_text(original) if original else "",
        "original_evidence": (
            extract_prebid_evidence(get_text(original))
            if original and (
                "PRE_BID_DATE" in get_fields(get_text(original))
                or "PRE_BID_VENUE" in get_fields(get_text(original))
            )
            else (get_text(original) if original else "")
        ),

        "revised_text": get_text(revised) if revised else "",
        "revised_evidence": (
            extract_prebid_evidence(get_text(revised))
            if revised and (
                "PRE_BID_DATE" in get_fields(get_text(revised))
                or "PRE_BID_VENUE" in get_fields(get_text(revised))
            )
            else (get_text(revised) if revised else "")
        ),

        "original_fields": (
            get_fields(get_text(original)) if original else []
        ),

        "revised_fields": (
            get_fields(get_text(revised)) if revised else []
        ),

        "similarity_score": round(float(score), 4),

        "reason": reason,

        "evidence_verified": False,

        "decision_status": "REQUIRES_MANUAL_VERIFICATION"
    }


def compare_documents(model, original_clauses, revised_clauses):

    print("\nFiltering document metadata...")

    original_valid = []
    revised_valid = []

    results = []

    for index, clause in enumerate(original_clauses):

        if is_metadata(get_text(clause)):

            record = make_record(
                "METADATA_IGNORED",
                clause,
                None,
                0.0,
                "Document header or metadata excluded from clause matching."
            )

            record["original_clause_index"] = index
            results.append(record)

        else:
            original_valid.append((index, clause))

    for index, clause in enumerate(revised_clauses):

        if is_metadata(get_text(clause)):

            record = make_record(
                "METADATA_IGNORED",
                None,
                clause,
                0.0,
                "Corrigendum heading or document metadata excluded from clause matching."
            )

            record["revised_clause_index"] = index
            results.append(record)

        else:
            revised_valid.append((index, clause))

    print("Original content paragraphs:", len(original_valid))
    print("Revised content paragraphs:", len(revised_valid))

    if not original_valid or not revised_valid:
        print("WARNING: No comparable content paragraphs found.")
        return results

    original_texts = [
        get_matching_text(
            get_text(clause),
            get_fields(get_text(clause))
        )
        for _, clause in original_valid
    ]

    revised_texts = [
        get_matching_text(
            get_text(clause),
            get_fields(get_text(clause))
        )
        for _, clause in revised_valid
    ]
    print("\nGenerating clause embeddings...")

    original_embeddings = model.encode(
        original_texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=True
    )

    revised_embeddings = model.encode(
        revised_texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=True
    )

    similarity_matrix = np.matmul(
        revised_embeddings,
        original_embeddings.T
    )

    original_fields_cache = [
        get_fields(text)
        for text in original_texts
    ]

    revised_fields_cache = [
        get_fields(text)
        for text in revised_texts
    ]

    candidates = []

    # --------------------------------------------------------
    # BUILD MATCHING CANDIDATES
    # --------------------------------------------------------

    for revised_position in range(len(revised_texts)):

        revised_fields = revised_fields_cache[revised_position]

        for original_position in range(len(original_texts)):

            original_fields = original_fields_cache[original_position]

            semantic_score = float(
                similarity_matrix[
                    revised_position
                ][
                    original_position
                ]
            )

            field_coverage, field_jaccard = field_scores(
                original_fields,
                revised_fields
            )

            if field_coverage > 0:

                combined_score = (
                    0.55 * field_coverage +
                    0.45 * max(0.0, semantic_score)
                )

                threshold = MIN_FIELD_MATCH_SCORE

            else:

                combined_score = max(0.0, semantic_score)
                threshold = MIN_SEMANTIC_ONLY_SCORE

            candidates.append({
                "revised_position": revised_position,
                "original_position": original_position,

                "semantic_score": semantic_score,

                "field_coverage": field_coverage,
                "field_jaccard": field_jaccard,

                "combined_score": combined_score,
                "threshold": threshold
            })

    # --------------------------------------------------------
    # GLOBAL ONE-TO-ONE MATCHING
    # --------------------------------------------------------

    candidates.sort(
        key=lambda item: item["combined_score"],
        reverse=True
    )

    used_original = set()
    used_revised = set()
    matched_pairs = []

    for candidate in candidates:

        original_position = candidate["original_position"]
        revised_position = candidate["revised_position"]

        if original_position in used_original:
            continue

        if revised_position in used_revised:
            continue

        score = candidate["combined_score"]

        if score < candidate["threshold"]:
            continue

        # Require some semantic support even when fields overlap.
        if (
            candidate["field_coverage"] > 0
            and candidate["semantic_score"] < MIN_FIELD_SEMANTIC_SCORE
        ):
            continue

        # Check whether another original paragraph is almost
        # equally suitable for this revised paragraph.
        alternatives = [
            item for item in candidates
            if item["revised_position"] == revised_position
            and item["original_position"] != original_position
            and item["combined_score"] >= candidate["threshold"]
        ]

        if alternatives:

            next_best = alternatives[0]["combined_score"]

            if (
                score - next_best < AMBIGUITY_MARGIN
                and candidate["field_coverage"] < 1.0
            ):
                continue

        used_original.add(original_position)
        used_revised.add(revised_position)

        matched_pairs.append(candidate)

    # --------------------------------------------------------
    # CLASSIFY MATCHED CLAUSES
    # --------------------------------------------------------

    for pair in matched_pairs:

        original_position = pair["original_position"]
        revised_position = pair["revised_position"]

        original_index, original = original_valid[original_position]
        revised_index, revised = revised_valid[revised_position]

        original_text = get_text(original)
        revised_text = get_text(revised)

        original_fields = set(get_fields(original_text))
        revised_fields = set(get_fields(revised_text))

        score = pair["combined_score"]


        date_pattern = re.compile(
            r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}"
            r"(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?\b"
        )

        date_fields = {
            "PRE_BID_DATE",
            "BID_END_DATE",
            "BID_OPENING_DATE"
        }

        original_dates = date_pattern.findall(original_text)
        revised_dates = date_pattern.findall(revised_text)

        has_date_field = bool(
            (original_fields | revised_fields) & date_fields
        )

        date_value_changed = (
            has_date_field
            and original_dates != revised_dates
            and bool(original_dates)
            and bool(revised_dates)
        )

        if date_value_changed:
            status = "MODIFIED"
            reason = (
                "A detected date/time value changed between "
                "the original and revised paragraphs. "
                "Manual verification is required."
            )

        elif original_text == revised_text:
            status = "UNCHANGED"
            reason = (
                "Original and revised paragraph text are identical."
            )

        elif (
            pair["semantic_score"] >= UNCHANGED_SCORE
            and original_fields == revised_fields
        ):
            status = "UNCHANGED"
            reason = (
                "Very strong semantic similarity and identical "
                "detected fields. Manual verification is still required."
            )

        else:
            status = "MODIFIED"
            reason = (
                "A corresponding original paragraph was identified "
                "using semantic similarity and detected field overlap. "
                "Differences require manual verification."
            )


        record = make_record(
            status,
            original,
            revised,
            score,
            reason
        )

        record["original_clause_index"] = original_index
        record["revised_clause_index"] = revised_index

        record["semantic_score"] = round(
            pair["semantic_score"], 4
        )

        record["field_coverage_score"] = round(
            pair["field_coverage"], 4
        )

        record["field_jaccard_score"] = round(
            pair["field_jaccard"], 4
        )

        results.append(record)

    # --------------------------------------------------------
    # UNMATCHED REVISED CLAUSES
    # --------------------------------------------------------

    for revised_position, (revised_index, revised) in enumerate(revised_valid):

        if revised_position in used_revised:
            continue

        revised_text = get_text(revised)
        revised_fields = set(get_fields(revised_text))

        if ADDITION_PATTERN.search(revised_text):

            status = "ADDED"
            reason = (
                "Addition-related wording was detected. "
                "The exact insertion context requires manual verification."
            )

        elif REMOVAL_PATTERN.search(revised_text):

            deletion_target = find_deletion_target(
                revised_text,
                original_valid,
                used_original
            )

            if deletion_target is not None:

                original_position, original_index, original = deletion_target
                used_original.add(original_position)

                record = make_record(
                    "REMOVED",
                    original,
                    revised,
                    1.0,
                    "Explicit deletion wording was found and linked "
                    "to exactly one original clause. Manual verification "
                    "is required."
                )

                record["original_clause_index"] = original_index
                record["revised_clause_index"] = revised_index
                results.append(record)
                continue

            status = "REQUIRES_MANUAL_REVIEW"
            reason = (
                "Deletion wording was detected, but the original "
                "clause could not be uniquely identified."
            )

        elif (
            "PRE_BID_VENUE" in revised_fields
            and not any(
                "PRE_BID_VENUE" in set(
                    get_fields(get_text(original_clause))
                )
                for _, original_clause in original_valid
            )
        ):

            status = "ADDED"
            reason = (
                "A pre-bid venue is explicitly present in the "
                "corrigendum, but no pre-bid venue field was detected "
                "in the original document. Manual verification is required."
            )

        else:

            status = "REQUIRES_MANUAL_REVIEW"
            reason = (
                "No sufficiently reliable original match was found. "
                "This may be new content or an ambiguous modification."
            )

        record = make_record(
            status,
            None,
            revised,
            0.0,
            reason
        )

        record["revised_clause_index"] = revised_index
        results.append(record)

    # --------------------------------------------------------
    # UNMATCHED ORIGINAL CLAUSES
    # --------------------------------------------------------

    for original_position, (original_index, original) in enumerate(original_valid):

        if original_position in used_original:
            continue

        record = make_record(
            "NOT_MENTIONED_IN_CORRIGENDUM",
            original,
            None,
            0.0,
            (
                "This original paragraph was not matched in the "
                "corrigendum. Absence from a corrigendum does not "
                "prove that the original requirement was removed."
            )
        )

        record["original_clause_index"] = original_index

        results.append(record)

    return results


def save_json(filename, records):

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    path = OUTPUT_DIR / filename

    with open(path, "w", encoding="utf-8") as file:

        json.dump(
            records,
            file,
            indent=4,
            ensure_ascii=False
        )

    print("Saved:", path)



def save_csv(filename, records):

    if not records:
        print(f"No records available for {filename}")
        return

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    path = OUTPUT_DIR / filename

    # Collect every field used by every record.
    fields = list(dict.fromkeys(
        key
        for record in records
        for key in record.keys()
    ))

    with open(
        path,
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=fields,
            extrasaction="ignore"
        )

        writer.writeheader()

        for record in records:

            row = {}

            for key, value in record.items():

                if isinstance(value, (list, dict)):
                    value = json.dumps(
                        value,
                        ensure_ascii=False
                    )

                row[key] = value

            writer.writerow(row)

    print("Saved:", path)



def main():

    print("=" * 70)
    print("TENDER AI - ADVANCED TENDER COMPARISON")
    print("=" * 70)

    if not ORIGINAL_FILE.exists():
        print("ERROR: Original clause file not found.")
        return

    if not REVISED_FILE.exists():
        print("ERROR: Revised clause file not found.")
        return

    original_clauses = load_clauses(ORIGINAL_FILE)
    revised_clauses = load_clauses(REVISED_FILE)

    if not original_clauses or not revised_clauses:
        print("ERROR: One or both clause files are empty.")
        return

    print("Original paragraphs:", len(original_clauses))
    print("Revised paragraphs:", len(revised_clauses))

    print("\nLoading multilingual semantic model...")

    model = SentenceTransformer(MODEL_NAME)

    print("Model loaded successfully.")

    results = compare_documents(
        model,
        original_clauses,
        revised_clauses
    )

    save_json(
        "advanced_clause_comparison.json",
        results
    )

    save_csv(
        "advanced_clause_comparison.csv",
        results
    )

    counts = {}

    for record in results:

        status = record["change_status"]
        counts[status] = counts.get(status, 0) + 1

    print("\n" + "=" * 70)
    print("ADVANCED COMPARISON SUMMARY")
    print("=" * 70)

    for status, count in sorted(counts.items()):
        print(f"{status}: {count}")

    print("\nTotal comparison records:", len(results))

    print("\nOutput folder:")
    print(OUTPUT_DIR)

    print("\nEvidence verified: NO")
    print("All classifications require manual verification.")
    print("\nAdvanced comparison completed!")


if __name__ == "__main__":
    main()
