
from pathlib import Path
import re
import json

BASE_DIR = Path(__file__).resolve().parent.parent

ORIGINAL_DIR = BASE_DIR / "data" / "processed" / "original"
REVISED_DIR = BASE_DIR / "data" / "processed" / "revised"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "changes"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

FIELDS = {
    "BID_SUBMISSION_START": [
        r"Bid\s+Start\s+Date(?:/Time)?",
        r"Bid\s+Submission\s+Start\s+Date"
    ],
    "BID_SUBMISSION_END": [
        r"Bid\s+End\s+Date(?:/Time)?",
        r"Bid\s+Submission\s+End\s+Date"
    ],
    "BID_OPENING": [
        r"Bid\s+Opening\s+Date(?:/Time)?"
    ]
}

DATE_TIME = re.compile(
    r"\b(\d{2}[-/]\d{2}[-/]\d{4})\s+"
    r"(\d{1,2}:\d{2}:\d{2})\b"
)


def extract_original_schedule(file_path):

    text = file_path.read_text(encoding="utf-8")
    results = {}

    pages = re.split(r"--- PAGE (\d+) ---", text)

    for index in range(1, len(pages), 2):

        page_number = int(pages[index])
        page_text = pages[index + 1]

        for field, patterns in FIELDS.items():

            for pattern in patterns:

                match = re.search(
                    pattern,
                    page_text,
                    re.IGNORECASE
                )

                if not match:
                    continue

                value = DATE_TIME.search(
                    page_text[match.end():match.end() + 100]
                )

                if value:
                    results[field] = {
                        "date": value.group(1),
                        "time": value.group(2),
                        "page": page_number,
                        "evidence": match.group() + " " + value.group()
                    }
                    break

    return results


def inspect_revised_deadline_mentions(file_path):

    text = file_path.read_text(encoding="utf-8")

    keywords = re.compile(
        r"bid\s+end|bid\s+opening|submission\s+date|"
        r"last\s+date\s+of\s+submission|"
        r"bid\s+submission\s+deadline|"
        r"deadline\s+for\s+submission|"
        r"extension\s+of\s+bid|"
        r"extended\s+upto|extended\s+up\s+to",
        re.IGNORECASE
    )

    mentions = []

    for match in keywords.finditer(text):

        start = max(0, match.start() - 100)
        end = min(len(text), match.end() + 180)

        context = " ".join(text[start:end].split())

        mentions.append({
            "matched_text": match.group(),
            "context": context
        })

    return mentions


def process_tender(tender_id):

    original_file = ORIGINAL_DIR / f"{tender_id}_original.txt"
    revised_file = REVISED_DIR / f"{tender_id}_revised.txt"

    if not original_file.exists() or not revised_file.exists():
        print(f"Missing files for {tender_id}")
        return

    original = extract_original_schedule(original_file)
    revised_mentions = inspect_revised_deadline_mentions(revised_file)

    comparison = {}

    for field, original_value in original.items():

        comparison[field] = {
            "original": original_value,
            "revised": None,
            "status": "MANUAL_REVIEW_REQUIRED"
        }

        if revised_mentions:
            comparison[field]["status"] = "POSSIBLE_CHANGE_MENTIONED"
            comparison[field]["revised_mentions"] = revised_mentions
        else:
            comparison[field]["status"] = (
                "NOT_MENTIONED_IN_CORRIGENDUM"
            )

    result = {
        "tender_id": tender_id,
        "comparison_type": "ORIGINAL_BID_SCHEDULE_VS_CORRIGENDUM",
        "deadline_comparison": comparison,
        "revised_deadline_mentions": revised_mentions,
        "warning": (
            "Absence from a corrigendum does not mean the deadline "
            "was unchanged or deleted."
        )
    }

    output_file = OUTPUT_DIR / f"{tender_id}_deadline_changes.json"

    output_file.write_text(
        json.dumps(result, indent=4, ensure_ascii=False),
        encoding="utf-8"
    )

    print(f"\nTender: {tender_id}")

    for field, details in comparison.items():
        print(f"{field}: {details['status']}")

        if details["status"] == "POSSIBLE_CHANGE_MENTIONED":
            for mention in details["revised_mentions"]:
                print(f"  Evidence: {mention['context']}")

    print(f"Saved: {output_file.name}")


if __name__ == "__main__":

    for number in range(1, 6):
        process_tender(f"TENDER_{number:03d}")
