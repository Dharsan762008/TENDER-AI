
from pathlib import Path
import pymupdf

# Project directory
BASE_DIR = Path(__file__).resolve().parent.parent

# Uploaded PDF files
UPLOAD_DIR = BASE_DIR / "data" / "raw" / "uploads"

ORIGINAL_PDF = UPLOAD_DIR / "original_tender.pdf"
REVISED_PDF = UPLOAD_DIR / "revised_corrigendum.pdf"

# Separate output folder for uploaded pair
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "uploads"


def extract_pdf(pdf_path, output_file):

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

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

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


def main():

    print("=" * 60)
    print("TENDER AI - UPLOADED PDF TEXT EXTRACTION")
    print("=" * 60)

    original_output = OUTPUT_DIR / "original_tender.txt"
    revised_output = OUTPUT_DIR / "revised_corrigendum.txt"

    original_success = extract_pdf(
        ORIGINAL_PDF,
        original_output
    )

    revised_success = extract_pdf(
        REVISED_PDF,
        revised_output
    )

    print("\n" + "=" * 60)

    if original_success and revised_success:
        print("RESULT: BOTH PDFS EXTRACTED SUCCESSFULLY")
    else:
        print("RESULT: EXTRACTION INCOMPLETE")
        print("Check the errors or warnings above.")

    print("=" * 60)


if __name__ == "__main__":
    main()
