
from pathlib import Path
import argparse
import re
import json

from user_workspace import get_user_workspace


BASE_DIR = Path(__file__).resolve().parent.parent

# Legacy demo paths
LEGACY_INPUT_DIR = BASE_DIR / "data" / "processed" / "uploads"
LEGACY_OUTPUT_DIR = LEGACY_INPUT_DIR / "clauses"


def detect_category(text):

    text_lower = text.lower()

    categories = {
        "Financial": [
            "turnover", "emd", "earnest money",
            "financial", "fee", "crore", "lakh"
        ],
        "Eligibility": [
            "experience", "eligible", "qualification",
            "bidder", "certificate"
        ],
        "Technical": [
            "technical", "specification", "hardware",
            "software", "performance"
        ],
        "Deadline": [
            "deadline", "submission date",
            "pre-bid", "opening date", "closing date"
        ],
        "Documentation": [
            "document", "attachment", "upload",
            "declaration", "proof"
        ]
    }

    for category, keywords in categories.items():
        if any(word in text_lower for word in keywords):
            return category

    return "General"


def segment_text(text):

    pages = re.split(r"--- PAGE (\d+) ---", text)

    clauses = []

    for index in range(1, len(pages), 2):

        page_number = int(pages[index])
        page_text = pages[index + 1]

        paragraphs = re.split(r"\n\s*\n", page_text)

        for paragraph in paragraphs:

            paragraph = paragraph.strip()

            if len(paragraph) < 25:
                continue

            clauses.append({
                "page": page_number,
                "category": detect_category(paragraph),
                "text": paragraph
            })

    return clauses


def process_document(input_file, output_file, output_dir):

    print(f"\nProcessing: {input_file.name}")

    if not input_file.exists():
        print("ERROR: Input file not found.")
        return False

    try:

        text = input_file.read_text(encoding="utf-8")
        clauses = segment_text(text)

        output_dir.mkdir(parents=True, exist_ok=True)

        with open(output_file, "w", encoding="utf-8") as file:
            json.dump(
                clauses,
                file,
                indent=4,
                ensure_ascii=False
            )

        print(f"Paragraphs found: {len(clauses)}")
        print(
            f"Pages represented: "
            f"{len(set(c['page'] for c in clauses))}"
        )
        print(f"Saved: {output_file}")

        if not clauses:
            print("WARNING: No paragraphs were extracted.")
            return False

        return True

    except Exception as error:
        print(f"ERROR: {error}")
        return False


def main(user_id=None):

    if user_id:
        workspace = get_user_workspace(user_id)
        input_dir = workspace["processed_dir"]
        output_dir = workspace["clause_dir"]
    else:
        input_dir = LEGACY_INPUT_DIR
        output_dir = LEGACY_OUTPUT_DIR

    original_input = input_dir / "original_tender.txt"
    revised_input = input_dir / "revised_corrigendum.txt"

    original_output = output_dir / "original_tender_clauses.json"
    revised_output = output_dir / "revised_corrigendum_clauses.json"

    print("=" * 60)
    print("TENDER AI - UPLOADED CLAUSE SEGMENTATION")
    print("=" * 60)

    original_success = process_document(
        original_input,
        original_output,
        output_dir
    )

    revised_success = process_document(
        revised_input,
        revised_output,
        output_dir
    )

    print("\n" + "=" * 60)

    if original_success and revised_success:
        print("RESULT: BOTH DOCUMENTS SEGMENTED SUCCESSFULLY")
    else:
        print("RESULT: SEGMENTATION INCOMPLETE")

    print("=" * 60)

    return original_success and revised_success


if __name__ == "__main__":

    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", default=None)

    args = parser.parse_args()

    main(user_id=args.user_id)
