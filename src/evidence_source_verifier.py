
import json
import re
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent

CHANGES_DIR = BASE_DIR / "data" / "processed" / "changes"
ORIGINAL_DIR = BASE_DIR / "data" / "processed" / "original"
REVISED_DIR = BASE_DIR / "data" / "processed" / "revised"

TENDER_IDS = [
    "TENDER_001",
    "TENDER_002",
    "TENDER_003",
    "TENDER_004",
    "TENDER_005"
]


def load_json(path):
    if not path.exists():
        return None

    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        print(f"JSON ERROR: {path.name}: {error}")
        return None


def load_text(path):
    if not path.exists():
        return None

    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        print(f"TEXT ERROR: {path.name}: {error}")
        return None


def split_pages(text):
    pages = {}
    current_page = None
    current_lines = []

    for line in text.splitlines():

        match = re.match(
            r"\s*---\s*PAGE\s+(\d+)\s*---\s*",
            line,
            re.IGNORECASE
        )

        if match:
            if current_page is not None:
                pages[current_page] = "\n".join(current_lines)

            current_page = int(match.group(1))
            current_lines = []

        elif current_page is not None:
            current_lines.append(line)

    if current_page is not None:
        pages[current_page] = "\n".join(current_lines)

    return pages


def normalize_digits(value):
    return re.sub(r"\D", "", str(value))


def date_exists_on_page(date_value, page_text):
    if not date_value or not page_text:
        return False

    target = normalize_digits(date_value)
    source = normalize_digits(page_text)

    if not target:
        return False

    # Exact normalized date/time match.
    if target in source:
        return True

    # If the report contains date and time, also check date alone.
    date_match = re.search(
        r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b",
        str(date_value)
    )

    if date_match:
        date_digits = normalize_digits(date_match.group())

        if date_digits in source:
            return True

    return False


def verify_reference(date_value, page_number, pages, side, event_type):

    result = {
        "side": side,
        "event_type": event_type,
        "reported_date": date_value,
        "reported_page": page_number,
        "page_exists": False,
        "date_found_on_page": False,
        "status": "NOT_VERIFIED",
        "message": ""
    }

    if page_number is None:
        result["status"] = "NO_PAGE_REFERENCE"
        result["message"] = "No page reference was provided."
        return result

    try:
        page_number = int(page_number)
    except (TypeError, ValueError):
        result["status"] = "INVALID_PAGE_REFERENCE"
        result["message"] = "Page reference is not a valid number."
        return result

    if page_number not in pages:
        result["status"] = "PAGE_NOT_FOUND"
        result["message"] = (
            f"Page {page_number} does not exist in the extracted document."
        )
        return result

    result["page_exists"] = True
    page_text = pages[page_number]

    if not date_value:
        result["status"] = "DATE_NOT_PROVIDED"
        result["message"] = (
            "Page exists, but no date value was provided for verification."
        )
        return result

    found = date_exists_on_page(date_value, page_text)

    result["date_found_on_page"] = found

    if found:
        result["status"] = "VERIFIED"
        result["message"] = (
            "Reported date was found on the referenced source page."
        )
    else:
        result["status"] = "DATE_NOT_FOUND"
        result["message"] = (
            "Page exists, but the reported date was not found there. "
            "Manual review is required."
        )

    return result


def verify_tender(tender_id):

    report_path = (
        CHANGES_DIR /
        f"{tender_id}_unified_intelligence_report.json"
    )

    report = load_json(report_path)

    if report is None:
        print(f"ERROR: Unified report missing for {tender_id}")
        return False

    original_path = (
        ORIGINAL_DIR / f"{tender_id}_original.txt"
    )

    revised_path = (
        REVISED_DIR / f"{tender_id}_revised.txt"
    )

    original_text = load_text(original_path)
    revised_text = load_text(revised_path)

    if original_text is None or revised_text is None:
        print(f"ERROR: Source text missing for {tender_id}")
        return False

    original_pages = split_pages(original_text)
    revised_pages = split_pages(revised_text)

    verification_records = []

    for event in report.get("date_changes", []):

        event_type = event.get("event_type")
        status = event.get("status")

        original_date = event.get("original_date")
        revised_date = event.get("revised_date")

        original_page = event.get("original_page")
        revised_page = event.get("revised_page")

        # Verify original evidence when a reference is available.
        if original_page is not None:
            original_result = verify_reference(
                original_date,
                original_page,
                original_pages,
                "ORIGINAL",
                event_type
            )
            verification_records.append(original_result)

        elif original_date:
            verification_records.append(
                verify_reference(
                    original_date,
                    None,
                    original_pages,
                    "ORIGINAL",
                    event_type
                )
            )

        # Verify revised evidence when a reference is available.
        if revised_page is not None:
            revised_result = verify_reference(
                revised_date,
                revised_page,
                revised_pages,
                "REVISED",
                event_type
            )
            verification_records.append(revised_result)

        elif revised_date:
            verification_records.append(
                verify_reference(
                    revised_date,
                    None,
                    revised_pages,
                    "REVISED",
                    event_type
                )
            )

        # Absence from a corrigendum is not a failed source check.
        if (
            status == "NOT_MENTIONED_IN_CORRIGENDUM"
            and revised_page is None
            and not revised_date
        ):
            verification_records.append({
                "side": "REVISED",
                "event_type": event_type,
                "reported_date": None,
                "reported_page": None,
                "page_exists": None,
                "date_found_on_page": None,
                "status": "NOT_APPLICABLE",
                "message": (
                    "No revised counterpart was identified. "
                    "This does not mean the event was deleted or unchanged."
                )
            })

    verified = sum(
        1 for item in verification_records
        if item["status"] == "VERIFIED"
    )

    not_applicable = sum(
        1 for item in verification_records
        if item["status"] == "NOT_APPLICABLE"
    )

    issues = [
        item for item in verification_records
        if item["status"] not in ["VERIFIED", "NOT_APPLICABLE"]
    ]

    if issues:
        overall_status = "MANUAL_REVIEW_REQUIRED"
    elif verification_records:
        overall_status = "PASSED"
    else:
        overall_status = "NO_EVIDENCE_TO_VERIFY"

    verification_report = {
        "tender_id": tender_id,
        "verification_title": "Evidence and Source Verification",

        "source_documents": {
            "original_file": original_path.name,
            "revised_file": revised_path.name,
            "original_pages_found": len(original_pages),
            "revised_pages_found": len(revised_pages)
        },

        "summary": {
            "total_verification_records": len(verification_records),
            "verified_records": verified,
            "not_applicable_records": not_applicable,
            "issues_found": len(issues),
            "overall_status": overall_status
        },

        "verification_records": verification_records,
        "issues": issues,

        "limitation": (
            "This program checks extracted text against reported page "
            "references. It does not establish legal interpretation, "
            "document authenticity, or complete semantic correctness."
        )
    }

    output_path = (
        CHANGES_DIR /
        f"{tender_id}_evidence_verification.json"
    )

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(
            verification_report,
            file,
            indent=4,
            ensure_ascii=False
        )

    print(f"\nTender: {tender_id}")
    print(f"Original pages: {len(original_pages)}")
    print(f"Revised pages: {len(revised_pages)}")
    print(f"Verified records: {verified}")
    print(f"Not applicable: {not_applicable}")
    print(f"Issues: {len(issues)}")
    print(f"Overall status: {overall_status}")
    print(f"Saved: {output_path.name}")

    return True


def main():

    print("=" * 60)
    print("EVIDENCE AND SOURCE VERIFICATION")
    print("=" * 60)

    successful = 0

    for tender_id in TENDER_IDS:
        if verify_tender(tender_id):
            successful += 1

    print("\n" + "=" * 60)
    print("FINAL VERIFICATION SUMMARY")
    print("=" * 60)

    print(f"Tenders processed: {successful}/{len(TENDER_IDS)}")

    if successful == len(TENDER_IDS):
        print("Evidence verification reports generated.")
    else:
        print("Some tenders could not be verified.")

    print("\nVerification process completed.")


if __name__ == "__main__":
    main()
