
import re
from pathlib import Path

FILES = [
    Path("data/processed/original/TENDER_005_original.txt"),
    Path("data/processed/revised/TENDER_005_revised.txt"),
]

DATE_PATTERN = re.compile(
    r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}"
    r"(?:\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?)?",
    re.IGNORECASE
)

for path in FILES:
    print("\n" + "=" * 65)
    print("DOCUMENT:", path.name)
    print("=" * 65)

    text = path.read_text(encoding="utf-8", errors="replace")

    for match in DATE_PATTERN.finditer(text):
        start = max(0, match.start() - 100)
        end = min(len(text), match.end() + 150)

        print("\nDATE:", match.group())
        print("CONTEXT:", " ".join(text[start:end].split()))
