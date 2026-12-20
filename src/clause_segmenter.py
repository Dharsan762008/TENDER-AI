
from pathlib import Path
import re
import json

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_FOLDERS = [
    BASE_DIR / "data" / "processed" / "original",
    BASE_DIR / "data" / "processed" / "revised"
]

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "clauses"

DATE_PATTERN = re.compile(
    r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\s+\d{1,2}:\d{2}(?::\d{2})?\b"
)

PREBID_HEADING = re.compile(r"Pre\s*[-]?\s*Bid\s+Detail", re.I)
PREBID_DATE = re.compile(r"Pre\s*[-]?\s*Bid\s+Date\s+and\s+Time", re.I)
PREBID_VENUE = re.compile(r"Pre\s*[-]?\s*Bid\s+Venue", re.I)

SECTION_END = re.compile(
    r"Technical Specifications|General Terms and Conditions",
    re.I
)


def detect_category(text):
    value = text.lower()

    categories = {
        "Financial": ["turnover", "emd", "earnest money", "financial", "fee", "crore", "lakh"],
        "Eligibility": ["experience", "eligible", "qualification", "bidder", "certificate"],
        "Technical": ["technical", "specification", "hardware", "software", "performance"],
        "Deadline": ["deadline", "submission date", "pre-bid", "opening date", "closing date"],
        "Documentation": ["document", "attachment", "upload", "declaration", "proof"]
    }

    for category, keywords in categories.items():
        if any(word in value for word in keywords):
            return category

    return "General"


def add_clause(records, page, text, category=None):
    text = re.sub(r"\s+", " ", text).strip()

    if len(text) >= 8:
        records.append({
            "page": page,
            "category": category or detect_category(text),
            "text": text
        })




def extract_prebid(lines, page):
    heading_index = next(
        (i for i, line in enumerate(lines) if PREBID_HEADING.search(line)),
        None
    )

    if heading_index is None:
        return [], None

    end_index = len(lines)

    for i in range(heading_index + 1, len(lines)):
        if SECTION_END.search(lines[i]):
            end_index = i
            break

    section = lines[heading_index + 1:end_index]
    records = []

    date_index = next(
        (i for i, line in enumerate(section) if PREBID_DATE.search(line)),
        None
    )

    venue_index = next(
        (i for i, line in enumerate(section) if PREBID_VENUE.search(line)),
        None
    )

    # Extract date
    date_value = None

    if date_index is not None:
        for line in section[date_index + 1:]:
            match = DATE_PATTERN.search(line)
            if match:
                date_value = match.group(0)
                break

    if date_value is None:
        for line in section:
            match = DATE_PATTERN.search(line)
            if match:
                date_value = match.group(0)
                break

    if date_value:
        add_clause(
            records, page,
            f"Pre-Bid Date and Time: {date_value}",
            "Deadline"
        )

    # Extract venue and online meeting instructions
    if venue_index is not None:
        venue_parts = []

        for line in section[venue_index + 1:]:
            line = line.strip()

            if not line:
                continue

            if PREBID_HEADING.search(line):
                break

            # Preserve the online-link instruction when it appears
            # on a line that also contains another Pre-Bid Date label.
            if re.search(r"Pre-Bid Date", line, re.I):
                online_match = re.search(
                    r"Online\s+Link\s+Provided\s+by\s+the\s+Corrigendum",
                    line,
                    re.I
                )

                if online_match:
                    venue_parts.append(online_match.group(0))

                break

            if re.search(r"Pre-Bid Queries|Queries received", line, re.I):
                break

            if line.startswith("*"):
                break

            if DATE_PATTERN.search(line):
                continue

            if venue_parts:
                previous = venue_parts[-1]

                if (
                    previous.rstrip().endswith(".")
                    or re.search(r"\b\d{6}\b", previous)
                    or previous.strip().lower() == "refer tender"
                ):
                    break

            venue_parts.append(line)

        if venue_parts:
            add_clause(
                records, page,
                "Pre-Bid Venue: " + " ".join(venue_parts),
                "Deadline"
            )

    return records, end_index




def segment_text(text):
    pages = re.split(r"--- PAGE (\d+) ---", text)
    clauses = []

    for index in range(1, len(pages), 2):
        page = int(pages[index])
        lines = pages[index + 1].splitlines()

        prebid_records, end_index = extract_prebid(lines, page)
        clauses.extend(prebid_records)

        if end_index is not None:
            start_index = next(
                i for i, line in enumerate(lines)
                if PREBID_HEADING.search(line)
            )
            lines = lines[:start_index] + lines[end_index:]

        paragraphs = re.split(r"\n\s*\n", "\n".join(lines))

        for paragraph in paragraphs:
            paragraph = paragraph.strip()
            if len(paragraph) >= 25:
                add_clause(clauses, page, paragraph)

    return clauses


def process_documents():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    total = 0

    for folder in INPUT_FOLDERS:
        if not folder.exists():
            continue

        for file in sorted(folder.glob("*.txt")):
            clauses = segment_text(file.read_text(encoding="utf-8"))
            output_file = OUTPUT_DIR / f"{file.stem}_clauses.json"

            output_file.write_text(
                json.dumps(clauses, indent=4, ensure_ascii=False),
                encoding="utf-8"
            )

            prebid_count = sum(
                1 for item in clauses
                if item["text"].startswith("Pre-Bid")
            )

            total += len(clauses)

            print(f"\n{file.name}")
            print(f"Records: {len(clauses)}")
            print(f"Pre-bid records: {prebid_count}")
            print(f"Saved: {output_file.name}")

    print(f"\nSegmentation completed. Total records: {total}")


if __name__ == "__main__":
    process_documents()
