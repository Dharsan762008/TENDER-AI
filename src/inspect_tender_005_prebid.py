
from pathlib import Path

files = [
    Path("data/processed/original/TENDER_005_original.txt"),
    Path("data/processed/revised/TENDER_005_revised.txt"),
]

keywords = [
    "pre-bid",
    "pre bid",
    "meeting",
    "date and time",
    "queries",
]

for path in files:
    print("\n" + "=" * 70)
    print("FILE:", path.name)
    print("=" * 70)

    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    for i, line in enumerate(lines):
        if any(word in line.lower() for word in keywords):
            print(f"\nLine {i + 1}:")
            start = max(0, i - 3)
            end = min(len(lines), i + 7)

            for j in range(start, end):
                print(f"{j + 1}: {lines[j]}")
