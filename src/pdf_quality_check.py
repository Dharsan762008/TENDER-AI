
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

FOLDERS = [
    BASE_DIR / "data" / "processed" / "original",
    BASE_DIR / "data" / "processed" / "revised"
]


def check_text_files():

    print("\n===== TENDER AI: PDF QUALITY CHECK =====")

    total = 0

    for folder in FOLDERS:

        print(f"\nFolder: {folder.name}")

        if not folder.exists():
            print("Folder not found!")
            continue

        files = list(folder.glob("*.txt"))

        for file in files:

            total += 1
            text = file.read_text(encoding="utf-8").strip()

            if len(text) == 0:
                status = "EMPTY - OCR MAY BE REQUIRED"
            elif len(text) < 100:
                status = "LOW TEXT - PLEASE REVIEW"
            else:
                status = "TEXT EXTRACTED SUCCESSFULLY"

            print(f"\nFile: {file.name}")
            print(f"Characters: {len(text)}")
            print(f"Status: {status}")

    print(f"\nTotal text files checked: {total}")


if __name__ == "__main__":
    check_text_files()
