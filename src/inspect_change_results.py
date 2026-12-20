
import json
from pathlib import Path

folders = [
    Path("data/processed/changes"),
    Path("data/processed")
]

files = {}

for folder in folders:
    if folder.exists():
        for pattern in [
            "TENDER_001_prebid_changes.json",
            "TENDER_001_deadline_changes.json"
        ]:
            for path in folder.rglob(pattern):
                files[path.name] = path

for filename, path in files.items():
    print(f"\n{'=' * 50}")
    print(f"FILE: {path}")
    print("=" * 50)

    with open(path, "r", encoding="utf-8") as file:
        data = json.load(file)

    print(json.dumps(data, indent=2, ensure_ascii=False))
