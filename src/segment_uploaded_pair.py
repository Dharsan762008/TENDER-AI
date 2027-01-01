from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src import user_workspace


def detect_category(text: str) -> str:
    text_lower = text.lower()

    categories = {
        "Financial": [
            "turnover", "emd", "earnest money",
            "financial", "fee", "crore", "lakh",
        ],
        "Eligibility": [
            "experience", "eligible", "qualification",
            "bidder", "certificate",
        ],
        "Technical": [
            "technical", "specification", "hardware",
            "software", "performance",
        ],
        "Deadline": [
            "deadline", "submission date",
            "pre-bid", "opening date", "closing date",
        ],
        "Documentation": [
            "document", "attachment", "upload",
            "declaration", "proof",
        ],
    }

    for category, keywords in categories.items():
        if any(word in text_lower for word in keywords):
            return category

    return "General"


def segment_text(text: str) -> list[dict]:
    pages = re.split(r"--- PAGE (\d+) ---", text)
    clauses: list[dict] = []

    for index in range(1, len(pages), 2):
        page_number = int(pages[index])
        page_text = pages[index + 1]
        paragraphs = re.split(r"\n\s*\n", page_text)

        for paragraph in paragraphs:
            paragraph = paragraph.strip()
            if len(paragraph) < 25:
                continue

            clauses.append(
                {
                    "page": page_number,
                    "category": detect_category(paragraph),
                    "text": paragraph,
                }
            )

    return clauses


def process_document(
    input_file: Path,
    output_file: Path,
    output_dir: Path,
    *,
    allowed_input_dir: Path | None = None,
) -> bool:
    """Segment extracted text and atomically write clauses inside output_dir."""
    print(f"\nProcessing: {input_file.name}")

    try:
        if allowed_input_dir is not None:
            input_file = user_workspace.resolve_path_within(
                allowed_input_dir,
                input_file.name,
                must_exist=True,
            )
        elif user_workspace.is_link_or_junction(input_file):
            print("ERROR: Refusing to read symbolic link input.")
            return False
        elif not input_file.exists() or not input_file.is_file():
            print("ERROR: Input file not found.")
            return False

        text = input_file.read_text(encoding="utf-8")
        clauses = segment_text(text)

        output_dir.mkdir(parents=True, exist_ok=True)
        user_workspace.atomic_write_json(
            output_file,
            clauses,
            allowed_dir=output_dir,
        )

        print(f"Paragraphs found: {len(clauses)}")
        print(
            f"Pages represented: {len(set(c['page'] for c in clauses))}"
        )
        print(f"Saved: {output_file.name}")

        if not clauses:
            print("WARNING: No paragraphs were extracted.")
            return False

        return True

    except (ValueError, FileNotFoundError, OSError, json.JSONDecodeError) as error:
        print(f"ERROR: {error}")
        return False


def main(user_id: str | None = None) -> bool:
    if not user_id:
        raise ValueError("Authenticated user ID is required.")

    uid = user_workspace.validate_user_id(user_id)

    with user_workspace.workspace_lock(uid, "processing"):
        workspace = user_workspace.initialize_user_workspace(uid)

        input_dir = workspace["processed_dir"]
        output_dir = workspace["clause_dir"]

        original_input = user_workspace.resolve_path_within(
            input_dir, "original_tender.txt", must_exist=False
        )
        revised_input = user_workspace.resolve_path_within(
            input_dir, "revised_corrigendum.txt", must_exist=False
        )

        original_output = user_workspace.resolve_path_within(
            output_dir, "original_tender_clauses.json", must_exist=False
        )
        revised_output = user_workspace.resolve_path_within(
            output_dir, "revised_corrigendum_clauses.json", must_exist=False
        )

        print("=" * 60)
        print("TENDER AI - UPLOADED CLAUSE SEGMENTATION")
        print("=" * 60)

        original_success = process_document(
            original_input,
            original_output,
            output_dir,
            allowed_input_dir=input_dir,
        )

        revised_success = process_document(
            revised_input,
            revised_output,
            output_dir,
            allowed_input_dir=input_dir,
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

    verified = user_workspace.verify_registered_user(args.user_id)
    ok = main(user_id=verified["id"])
    sys.exit(0 if ok else 1)
