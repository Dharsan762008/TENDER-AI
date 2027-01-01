from __future__ import annotations

import argparse
from pathlib import Path
import sys

import pymupdf

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from src import user_workspace


def extract_pdf(
    pdf_path: Path,
    output_file: Path,
    output_dir: Path,
    *,
    allowed_input_dir: Path | None = None,
) -> bool:
    """Extract text from a validated user PDF and write it atomically."""
    print(f"\nProcessing: {pdf_path.name}")

    try:
        if allowed_input_dir is not None:
            pdf_path = user_workspace.resolve_path_within(
                allowed_input_dir,
                pdf_path.name,
                must_exist=True,
            )
        elif user_workspace.is_link_or_junction(pdf_path):
            print("ERROR: Refusing to read symbolic link PDF.")
            return False
        elif not pdf_path.exists() or not pdf_path.is_file():
            print(f"ERROR: File not found: {pdf_path.name}")
            return False

        file_size = pdf_path.stat().st_size
        if file_size <= 0:
            print("ERROR: PDF file is empty.")
            return False
        if file_size > user_workspace.MAX_TENDER_PDF_BYTES:
            limit_mb = user_workspace.MAX_TENDER_PDF_BYTES // (1024 * 1024)
            print(f"ERROR: PDF exceeds {limit_mb} MB limit.")
            return False

        extracted_pages: list[str] = []
        with pymupdf.open(pdf_path) as document:
            total_pages = len(document)

            for page_number, page in enumerate(document, start=1):
                page_text = page.get_text("text")
                extracted_pages.append(
                    f"\n--- PAGE {page_number} ---\n{page_text}"
                )

        full_text = "\n".join(extracted_pages)

        output_dir.mkdir(parents=True, exist_ok=True)
        user_workspace.atomic_write_text(
            output_file,
            full_text,
            encoding="utf-8",
            allowed_dir=output_dir,
        )

        print(f"Pages extracted: {total_pages}")
        print(f"Characters extracted: {len(full_text)}")
        print(f"Saved: {output_file.name}")

        if not full_text.strip():
            print("WARNING: No selectable text found in this PDF.")
            return False

        return True

    except (ValueError, FileNotFoundError, OSError, RuntimeError) as error:
        print(f"ERROR: {error}")
        return False


def main(user_id: str | None = None) -> bool:
    if not user_id:
        raise ValueError("Authenticated user ID is required.")

    uid = user_workspace.validate_user_id(user_id)

    with user_workspace.workspace_lock(uid, "processing"):
        workspace = user_workspace.initialize_user_workspace(uid)

        upload_dir = workspace["upload_dir"]
        output_dir = workspace["processed_dir"]

        original_pdf = user_workspace.resolve_path_within(
            upload_dir, "original_tender.pdf", must_exist=False
        )
        revised_pdf = user_workspace.resolve_path_within(
            upload_dir, "revised_corrigendum.pdf", must_exist=False
        )

        original_output = user_workspace.resolve_path_within(
            output_dir, "original_tender.txt", must_exist=False
        )
        revised_output = user_workspace.resolve_path_within(
            output_dir, "revised_corrigendum.txt", must_exist=False
        )

        print("=" * 60)
        print("TENDER AI - UPLOADED PDF TEXT EXTRACTION")
        print("=" * 60)

        original_success = extract_pdf(
            original_pdf,
            original_output,
            output_dir,
            allowed_input_dir=upload_dir,
        )

        revised_success = extract_pdf(
            revised_pdf,
            revised_output,
            output_dir,
            allowed_input_dir=upload_dir,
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

    verified = user_workspace.verify_registered_user(args.user_id)
    ok = main(user_id=verified["id"])
    sys.exit(0 if ok else 1)
