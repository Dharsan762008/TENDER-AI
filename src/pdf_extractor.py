
from pathlib import Path
import pymupdf

# Project directory
BASE_DIR = Path(__file__).resolve().parent.parent

# Input folders
ORIGINAL_DIR = BASE_DIR / "data" / "raw" / "original"
REVISED_DIR = BASE_DIR / "data" / "raw" / "revised"

# Output folders
OUTPUT_ORIGINAL = BASE_DIR / "data" / "processed" / "original"
OUTPUT_REVISED = BASE_DIR / "data" / "processed" / "revised"


def extract_pdf(pdf_path, output_folder):

    print(f"\nReading: {pdf_path.name}")

    try:
        document = pymupdf.open(pdf_path)

        extracted_text = []

        for page_number, page in enumerate(document, start=1):

            text = page.get_text("text")

            extracted_text.append(
                f"\n--- PAGE {page_number} ---\n{text}"
            )

        document.close()

        # Save extracted text
        output_folder.mkdir(parents=True, exist_ok=True)

        output_file = output_folder / f"{pdf_path.stem}.txt"

        output_file.write_text(
            "\n".join(extracted_text),
            encoding="utf-8"
        )

        print(f"Pages extracted: {len(extracted_text)}")
        print(f"Saved: {output_file}")

    except Exception as error:
        print(f"Error reading {pdf_path.name}: {error}")


def process_folder(input_folder, output_folder):

    if not input_folder.exists():
        print(f"Folder not found: {input_folder}")
        return

    pdf_files = list(input_folder.glob("*.pdf"))

    if not pdf_files:
        print(f"No PDF files found in {input_folder}")
        return

    for pdf_file in pdf_files:
        extract_pdf(pdf_file, output_folder)


def main():

    print("================================")
    print("       TENDER AI")
    print("   PDF TEXT EXTRACTION")
    print("================================")

    process_folder(ORIGINAL_DIR, OUTPUT_ORIGINAL)

    process_folder(REVISED_DIR, OUTPUT_REVISED)

    print("\nPDF extraction completed!")


if __name__ == "__main__":
    main()
