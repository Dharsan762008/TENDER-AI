
from pathlib import Path
import json
from rapidfuzz import fuzz

BASE_DIR = Path(__file__).resolve().parent.parent

CLAUSE_DIR = BASE_DIR / "data" / "processed" / "clauses"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "changes"

# Initial thresholds. We will tune these after reviewing results.
MATCH_THRESHOLD = 50
UNCHANGED_THRESHOLD = 95


def load_clauses(file_path):
    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def normalize(text):
    return " ".join(text.lower().split())


def get_similarity(text1, text2):
    return fuzz.ratio(
        normalize(text1),
        normalize(text2)
    )


def match_clauses(original_clauses, revised_clauses):

    candidates = []

    # Compare every original clause with every revised clause.
    for original_index, original in enumerate(original_clauses):
        for revised_index, revised in enumerate(revised_clauses):

            score = get_similarity(
                original["text"],
                revised["text"]
            )

            candidates.append({
                "original_index": original_index,
                "revised_index": revised_index,
                "similarity": round(score, 2)
            })

    # Process the strongest matches first.
    candidates.sort(
        key=lambda item: item["similarity"],
        reverse=True
    )

    used_original = set()
    used_revised = set()
    changes = []

    # Match each clause only once.
    for candidate in candidates:

        oi = candidate["original_index"]
        ri = candidate["revised_index"]
        score = candidate["similarity"]

        if score < MATCH_THRESHOLD:
            continue

        if oi in used_original or ri in used_revised:
            continue

        original = original_clauses[oi]
        revised = revised_clauses[ri]

        if score >= UNCHANGED_THRESHOLD:
            change_type = "UNCHANGED"
        else:
            change_type = "MODIFIED"

        changes.append({
            "change_type": change_type,
            "similarity": score,
            "original_clause": original["text"],
            "revised_clause": revised["text"],
            "original_page": original["page"],
            "revised_page": revised["page"],
            "original_category": original.get("category", "General"),
            "revised_category": revised.get("category", "General")
        })

        used_original.add(oi)
        used_revised.add(ri)

    # Original clauses without a match are deleted.
    for index, clause in enumerate(original_clauses):

        if index not in used_original:
            changes.append({
                "change_type": "DELETED",
                "similarity": 0,
                "original_clause": clause["text"],
                "revised_clause": None,
                "original_page": clause["page"],
                "revised_page": None,
                "original_category": clause.get("category", "General"),
                "revised_category": None
            })

    # Revised clauses without a match are added.
    for index, clause in enumerate(revised_clauses):

        if index not in used_revised:
            changes.append({
                "change_type": "ADDED",
                "similarity": 0,
                "original_clause": None,
                "revised_clause": clause["text"],
                "original_page": None,
                "revised_page": clause["page"],
                "original_category": None,
                "revised_category": clause.get("category", "General")
            })

    return changes


def process_tenders():

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    original_files = sorted(
        CLAUSE_DIR.glob("*_original_clauses.json")
    )

    total_changes = 0

    for original_file in original_files:

        tender_id = original_file.name.replace(
            "_original_clauses.json", ""
        )

        revised_file = CLAUSE_DIR / (
            f"{tender_id}_revised_clauses.json"
        )

        if not revised_file.exists():
            print(f"\nRevised file missing: {tender_id}")
            continue

        original_clauses = load_clauses(original_file)
        revised_clauses = load_clauses(revised_file)

        changes = match_clauses(
            original_clauses,
            revised_clauses
        )

        output_file = OUTPUT_DIR / f"{tender_id}_changes.json"

        with open(output_file, "w", encoding="utf-8") as file:
            json.dump(changes, file, indent=4, ensure_ascii=False)

        counts = {
            "UNCHANGED": 0,
            "MODIFIED": 0,
            "ADDED": 0,
            "DELETED": 0
        }

        for change in changes:
            counts[change["change_type"]] += 1

        total_changes += len(changes)

        print(f"\nTender: {tender_id}")
        print(f"Original clauses: {len(original_clauses)}")
        print(f"Revised clauses: {len(revised_clauses)}")
        print(f"Unchanged: {counts['UNCHANGED']}")
        print(f"Modified: {counts['MODIFIED']}")
        print(f"Added: {counts['ADDED']}")
        print(f"Deleted: {counts['DELETED']}")
        print(f"Saved: {output_file.name}")

    print("\n========== PHASE 3 SUMMARY ==========")
    print(f"Total comparison records: {total_changes}")
    print("Clause matching completed!")


if __name__ == "__main__":
    process_tenders()
