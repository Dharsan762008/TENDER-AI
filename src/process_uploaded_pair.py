
from pathlib import Path
import argparse

import pymupdf

from user_workspace import get_user_workspace


BASE_DIR = Path(__file__).resolve().parent.parent

# Legacy paths retained for the original demo workflow.
LEGACY_UPLOAD_DIR = BASE_DIR / "data" / "raw" / "uploads"
LEGACY_OUTPUT_DIR = BASE_DIR / "data" / "processed" / "uploads"


def extract_pdf(pdf_path, output_file, output_dir):

    print(f"\nProcessing: {pdf_path.name}")

    if not pdf_path.exists():
        print(f"ERROR: File not found: {pdf_path}")
        return False

    try:
        extracted_pages = []

        with pymupdf.open(pdf_path) as document:
            total_pages = len(document)

            for page_number, page in enumerate(document, start=1):
                page_text = page.get_text("text")

                extracted_pages.append(
                    f"\n--- PAGE {page_number} ---\n{page_text}"
                )

        full_text = "\n".join(extracted_pages)

        output_dir.mkdir(parents=True, exist_ok=True)

        output_file.write_text(
            full_text,
            encoding="utf-8"
        )

        print(f"Pages extracted: {total_pages}")
        print(f"Characters extracted: {len(full_text)}")
        print(f"Saved: {output_file}")

        if not full_text.strip():
            print("WARNING: No selectable text found in this PDF.")
            return False

        return True

    except Exception as error:
        print(f"ERROR: {error}")
        return False


def main(user_id=None):

    if user_id:
        workspace = get_user_workspace(user_id)

        upload_dir = workspace["upload_dir"]
        output_dir = workspace["processed_dir"]
    else:
        upload_dir = LEGACY_UPLOAD_DIR
        output_dir = LEGACY_OUTPUT_DIR

    original_pdf = upload_dir / "original_tender.pdf"
    revised_pdf = upload_dir / "revised_corrigendum.pdf"

    original_output = output_dir / "original_tender.txt"
    revised_output = output_dir / "revised_corrigendum.txt"

    print("=" * 60)
    print("TENDER AI - UPLOADED PDF TEXT EXTRACTION")
    print("=" * 60)

    original_success = extract_pdf(
        original_pdf,
        original_output,
        output_dir
    )

    revised_success = extract_pdf(
        revised_pdf,
        revised_output,
        output_dir
    )

    print("\n" + "=" * 60)

    if original_success and revised_success:
        print("RESULT: BOTH PDFS EXTRACTED SUCCESSFULLY")
    else:
        print("RESULT: EXTRACTION INCOMPLETE")
        print("Check the errors or warnings above.")

    print("=" * 60)

    return original_success and revised_success


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", default=None)

    args = parser.parse_args()

    main(user_id=args.user_id)
