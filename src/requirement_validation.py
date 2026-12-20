
from pathlib import Path
import json
import re
from collections import Counter

BASE_DIR = Path(__file__).resolve().parent.parent

REQUIREMENTS_DIR = BASE_DIR / "data" / "processed" / "requirements"
ORIGINAL_DIR = BASE_DIR / "data" / "processed" / "original"
REVISED_DIR = BASE_DIR / "data" / "processed" / "revised"


def load_page_text(file_path):
    text = file_path.read_text(encoding="utf-8")

    parts = re.split(r"--- PAGE (\d+) ---", text)

    pages = {}

    for i in range(1, len(parts), 2):
        page_number = int(parts[i])
        page_content = parts[i + 1]
        pages[page_number] = page_content

    return pages


def validate_requirements():
    total = 0
    valid = 0
    invalid = 0

    for requirement_file in sorted(REQUIREMENTS_DIR.glob("*_requirements.json")):

        document_name = requirement_file.stem.replace(
            "_requirements", ""
        )

        if document_name.endswith("_original"):
            text_file = ORIGINAL_DIR / f"{document_name}.txt"
        else:
            text_file = REVISED_DIR / f"{document_name}.txt"

        if not text_file.exists():
            print(f"\nSource text missing: {text_file.name}")
            continue

        with open(requirement_file, "r", encoding="utf-8") as f:
            requirements = json.load(f)

        pages = load_page_text(text_file)

        type_counts = Counter()

        print(f"\nDocument: {document_name}")
        print(f"Extracted requirements: {len(requirements)}")

        for item in requirements:
            total += 1
            requirement_type = item["type"]
            type_counts[requirement_type] += 1

            page_number = item["page"]
            value = item["value"]

            page_content = pages.get(page_number, "")

            normalized_value = re.sub(r"[:]", "", value)

            if requirement_type == "pre_bid":
                date_time_match = re.search(
                    r"\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}:\d{2}",
                    value
                )

                if date_time_match:
                    normalized_value = re.sub(
                        r"\s+", " ", date_time_match.group()
                    ).replace(":", "").strip().casefold()
            normalized_value = re.sub(
                r"\s+", " ", normalized_value
            ).strip().casefold()

            normalized_page = re.sub(r"[:]", "", page_content)
            normalized_page = re.sub(
                r"\s+", " ", normalized_page
            ).strip().casefold()

            if (
                normalized_value in normalized_page
                or (
                    requirement_type == "pre_bid"
                    and any(
    re.sub(
        r"\s+", " ",
        re.sub(r"[:]", "", part)
    ).strip().casefold() in normalized_page
    for part in re.split(r"[:]", value, maxsplit=1)[1:]
    if part.strip()
)
                )
            ):
                valid += 1
            else:
                invalid += 1
                print(
                    f"  CHECK: {requirement_type} | Page {page_number}"
                )
                print(f"  Text: {value[:100]}")

        print("Requirement types:", dict(type_counts))

    print("\n========== VALIDATION SUMMARY ==========")
    print(f"Total requirements: {total}")
    print(f"Verified matches: {valid}")
    print(f"Unverified matches: {invalid}")

    if total > 0:
        accuracy = (valid / total) * 100
        print(f"Source verification rate: {accuracy:.2f}%")

    print("\nValidation completed!")


if __name__ == "__main__":
    validate_requirements()
