
import re
from pathlib import Path

path = Path(
    "data/processed/original/TENDER_005_original.txt"
)

text = path.read_text(encoding="utf-8", errors="replace")

dates = [
    "21-11-2026 21:00:00",
    "22-11-2026 21:00:00",
    "13-11-2026 09:00:00",
]

for date in dates:
    position = text.find(date)

    print("\n" + "=" * 60)
    print("DATE:", date)

    if position == -1:
        print("Date not found")
        continue

    start = max(0, position - 500)
    end = min(len(text), position + 150)

    print("PRECEDING TEXT:")
    print(repr(text[start:position]))

    print("\nFOLLOWING TEXT:")
    print(repr(text[position:end]))
