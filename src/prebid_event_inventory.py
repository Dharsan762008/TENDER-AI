
import re
import json
from pathlib import Path

DOCUMENT_TYPES = ["original", "revised"]

DATE_PATTERN = re.compile(
    r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}"
    r"(?:\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?)?",
    re.IGNORECASE
)

LABELS = [
    ("BID_SUBMISSION_END", r"Bid End Date\s*/\s*Time"),
    ("BID_OPENING", r"Bid Opening\s*Date\s*/\s*Time"),
    ("FORMAL_PREBID", r"Pre-Bid\s*Date\s*and\s*Time"),
    ("ADDITIONAL_PREBID_REFERENCE", r"Pre-Bid\s+Date(?!\s+and\s+Time)"),
    ("DOCUMENT_DATE", r"\bDated\b"),
]


def find_nearest_label(text, date_position):
    normalized = re.sub(r"\s+", " ", text)
    prefix = re.sub(r"\s+", " ", text[:date_position])
    normalized_position = len(prefix)

    candidates = []

    for event_type, pattern in LABELS:
        for match in re.finditer(pattern, normalized, re.IGNORECASE):
            if match.end() <= normalized_position:
                distance = normalized_position - match.end()

                if distance <= 500:
                    candidates.append((match.end(), event_type))

    if not candidates:
        return "UNCLASSIFIED"

    return max(candidates, key=lambda item: item[0])[1]


def inspect_document(path):
    content = path.read_text(encoding="utf-8", errors="replace")
    events = []

    pages = re.split(r"--- PAGE (\d+) ---", content)

    for i in range(1, len(pages), 2):
        page_number = int(pages[i])
        page_text = pages[i + 1]

        for match in DATE_PATTERN.finditer(page_text):
            start = max(0, match.start() - 150)
            end = min(len(page_text), match.end() + 150)

            events.append({
                "date": match.group().strip(),
                "event_type": find_nearest_label(page_text, match.start()),
                "page": page_number,
                "context": " ".join(page_text[start:end].split())
            })

    return events


for tender_number in range(1, 6):
    tender_id = f"TENDER_{tender_number:03d}"

    for document_type in DOCUMENT_TYPES:
        path = Path(
            f"data/processed/{document_type}/"
            f"{tender_id}_{document_type}.txt"
        )

        if not path.exists():
            print("\nMISSING:", path)
            continue

        events = inspect_document(path)

        output = {
            "tender_id": tender_id,
            "document": path.name,
            "total_date_events": len(events),
            "events": events
        }

        output_path = (
            Path("data/processed/changes")
            / f"{tender_id}_{document_type}_event_inventory.json"
        )

        output_path.parent.mkdir(parents=True, exist_ok=True)

        output_path.write_text(
            json.dumps(output, indent=4),
            encoding="utf-8"
        )

        print(f"\n{tender_id} | {document_type.upper()}")
        print("Date events:", len(events))

        for event in events:
            print(
                event["event_type"],
                "|", event["date"],
                "| Page:", event["page"]
            )

        print("Saved:", output_path)
