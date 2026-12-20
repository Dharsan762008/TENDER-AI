
from pathlib import Path
import re

BASE_DIR = Path(__file__).resolve().parent.parent
REVISED_DIR = BASE_DIR / "data" / "processed" / "revised"

DATE_PATTERN = re.compile(
    r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b"
)

TIME_PATTERN = re.compile(
    r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?\b",
    re.IGNORECASE
)

KEYWORDS = re.compile(
    r"bid|submission|opening|deadline|end date|"
    r"extended|extension|last date|due date|"
    r"validity|corrigendum|date|time",
    re.IGNORECASE
)


def inspect_document(file_path):

    text = file_path.read_text(encoding="utf-8")

    pages = re.split(r"--- PAGE (\d+) ---", text)

    for index in range(1, len(pages), 2):

        page_number = int(pages[index])
        page_text = pages[index + 1]

        matches = list(DATE_PATTERN.finditer(page_text))

        for match in matches:

            start = max(0, match.start() - 180)
            end = min(len(page_text), match.end() + 220)

            context = page_text[start:end]

            if not KEYWORDS.search(context):
                continue

            time_match = TIME_PATTERN.search(
                page_text[match.end():match.end() + 60]
            )

            time = time_match.group() if time_match else "Not found"

            print("-" * 65)
            print(f"Page: {page_number}")
            print(f"Date: {match.group()}")
            print(f"Time: {time}")
            print(f"Context: {' '.join(context.split())}")


if __name__ == "__main__":

    for number in range(1, 6):

        file_path = (
            REVISED_DIR / f"TENDER_{number:03d}_revised.txt"
        )

        print("\n" + "=" * 65)
        print(f"TENDER_{number:03d} — REVISED CORRIGENDUM")
        print("=" * 65)

        if file_path.exists():
            inspect_document(file_path)
        else:
            print("File not found.")
