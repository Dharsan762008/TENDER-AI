
from pathlib import Path
from datetime import datetime
import re
import json

BASE_DIR = Path(__file__).resolve().parent.parent

ORIGINAL_DIR = BASE_DIR / "data" / "processed" / "original"
REVISED_DIR = BASE_DIR / "data" / "processed" / "revised"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "changes"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

DATE_PATTERN = re.compile(
    r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b"
)

TIME_PATTERN = re.compile(
    r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?\b",
    re.IGNORECASE
)

LABEL_PATTERN = re.compile(
    r"Pre\s*[- ]?\s*Bid\s+Date\s+and\s+Time",
    re.IGNORECASE
)


def extract_prebid_evidence(file_path):

    text = file_path.read_text(encoding="utf-8")
    results = []

    pages = re.split(r"--- PAGE (\d+) ---", text)

    for index in range(1, len(pages), 2):

        page_number = int(pages[index])
        page_text = pages[index + 1]

        for label in LABEL_PATTERN.finditer(page_text):

            remaining_text = page_text[label.end():]

            date_match = DATE_PATTERN.search(
                remaining_text[:180]
            )

            if not date_match:
                continue

            date = date_match.group()

            after_date = remaining_text[
                date_match.end():date_match.end() + 50
            ]

            time_match = TIME_PATTERN.search(after_date)

            if not time_match:
                continue

            time = time_match.group().strip()

            evidence = {
                "date": date,
                "time": time,
                "page": page_number,
                "context": " ".join(
                    page_text[
                        max(0, label.start() - 80):
                        min(len(page_text), label.end() + date_match.end() + 80)
                    ].split()
                )
            }

            results.append(evidence)

    return results


def parse_datetime(evidence):

    date = evidence["date"]
    time = evidence["time"]

    formats = [
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d-%m-%Y %I:%M:%S %p",
        "%d-%m-%Y %I:%M %p",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(f"{date} {time}", fmt)
        except ValueError:
            continue

    raise ValueError(f"Cannot parse date/time: {date} {time}")


def compare_prebid(original, revised):

    if len(original) != 1 or len(revised) != 1:
        return {
            "status": "MANUAL_REVIEW_REQUIRED",
            "reason": "Expected exactly one matching pre-bid date/time field."
        }

    old_dt = parse_datetime(original[0])
    new_dt = parse_datetime(revised[0])

    difference = new_dt - old_dt
    total_seconds = int(abs(difference.total_seconds()))

    days = total_seconds // 86400
    hours = (total_seconds % 86400) // 3600
    minutes = (total_seconds % 3600) // 60

    if difference.total_seconds() > 0:
        direction = "POSTPONED"
    elif difference.total_seconds() < 0:
        direction = "ADVANCED"
    else:
        direction = "UNCHANGED"

    return {
        "status": direction,
        "original_datetime": old_dt.strftime("%d-%m-%Y %H:%M:%S"),
        "revised_datetime": new_dt.strftime("%d-%m-%Y %H:%M:%S"),
        "difference": {
            "days": days,
            "hours": hours,
            "minutes": minutes
        },
        "original_page": original[0]["page"],
        "revised_page": revised[0]["page"],
        "validation": "EXTRACTION_MATCHED_FIELD_REQUIRES_SOURCE_REVIEW"
    }


def process_tender(tender_id):

    original_file = ORIGINAL_DIR / f"{tender_id}_original.txt"
    revised_file = REVISED_DIR / f"{tender_id}_revised.txt"

    if not original_file.exists() or not revised_file.exists():
        print(f"Missing document: {tender_id}")
        return

    original = extract_prebid_evidence(original_file)
    revised = extract_prebid_evidence(revised_file)

    comparison = compare_prebid(original, revised)

    result = {
        "tender_id": tender_id,
        "change_category": "PRE_BID_DATE_AND_TIME",
        "original_evidence": original,
        "revised_evidence": revised,
        "comparison": comparison
    }

    output_file = OUTPUT_DIR / f"{tender_id}_prebid_changes.json"

    output_file.write_text(
        json.dumps(result, indent=4, ensure_ascii=False),
        encoding="utf-8"
    )

    print(f"\nTender: {tender_id}")
    print(f"Status: {comparison['status']}")

    if comparison["status"] != "MANUAL_REVIEW_REQUIRED":
        print(f"Original: {comparison['original_datetime']}")
        print(f"Revised:  {comparison['revised_datetime']}")

        diff = comparison["difference"]

        print(
            f"Time difference: {diff['days']} days, "
            f"{diff['hours']} hours, {diff['minutes']} minutes"
        )

        print(f"Original page: {comparison['original_page']}")
        print(f"Revised page: {comparison['revised_page']}")
    else:
        print(comparison["reason"])

    print(f"Saved: {output_file.name}")


if __name__ == "__main__":

    for number in range(1, 6):
        process_tender(f"TENDER_{number:03d}")
