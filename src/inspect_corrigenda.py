
from pathlib import Path
import re

BASE_DIR = Path(__file__).resolve().parent.parent

ORIGINAL_DIR = BASE_DIR / "data" / "processed" / "original"
REVISED_DIR = BASE_DIR / "data" / "processed" / "revised"

def inspect_prebid(folder, suffix):
    print(f"\n========== {suffix.upper()} DOCUMENTS ==========")

    for file in sorted(folder.glob(f"*_{suffix}.txt")):
        text = file.read_text(encoding="utf-8")

        print(f"\nDocument: {file.name}")

        matches = list(re.finditer(r"pre[- ]bid", text, re.IGNORECASE))

        if not matches:
            print("No pre-bid information found.")
            continue

        for match in matches[:3]:
            start = max(0, match.start() - 100)
            end = min(len(text), match.end() + 350)

            print("-" * 50)
            print(text[start:end].replace("\n", " "))


inspect_prebid(ORIGINAL_DIR, "original")
inspect_prebid(REVISED_DIR, "revised")
