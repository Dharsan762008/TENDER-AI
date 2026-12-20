
from pathlib import Path

REVISED_DIR = Path("data/processed/revised")

for path in sorted(REVISED_DIR.glob("*_revised.txt")):
    print("\n" + "=" * 70)
    print("FILE:", path.name)
    print("=" * 70)

    text = path.read_text(
        encoding="utf-8",
        errors="replace"
    )

    print(text[:6000])

    if len(text) > 6000:
        print("\n[Remaining text omitted]")
