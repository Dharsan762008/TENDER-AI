
from pathlib import Path
import re

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_FOLDERS = [
    BASE_DIR / "data" / "processed" / "original",
    BASE_DIR / "data" / "processed" / "revised"
]


def clean_text(text):

    # Normalize line endings
    text = text.replace("\r\n", "\n")

    # Remove unnecessary spaces
    text = re.sub(r"[ \t]+", " ", text)

    # Remove excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)

    # Remove spaces at the beginning and end
    text = text.strip()

    return text


def process_files():

    total = 0

    for folder in INPUT_FOLDERS:

        if not folder.exists():
            print(f"Folder not found: {folder}")
            continue

        for file in folder.glob("*.txt"):

            original_text = file.read_text(
                encoding="utf-8"
            )

            cleaned_text = clean_text(original_text)

            file.write_text(
                cleaned_text,
                encoding="utf-8"
            )

            total += 1

            print(f"Cleaned: {file.name}")

    print("\nText cleaning completed!")
    print(f"Total files cleaned: {total}")


if __name__ == "__main__":
    process_files()
