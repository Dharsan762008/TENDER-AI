
import json
import re
from pathlib import Path

ORIGINAL_DIR = Path("data/processed/original")
REVISED_DIR = Path("data/processed/revised")
OUTPUT_DIR = Path("data/processed/changes")

KEYWORDS = {
    "FINANCIAL": [
        "emd", "earnest money", "turnover", "annual turnover",
        "financial capacity", "security deposit", "processing fee"
    ],
    "ELIGIBILITY": [
        "experience", "eligibility", "certificate",
        "registration", "past performance", "similar work"
    ],
    "TECHNICAL": [
        "technical specification", "technical requirement",
        "capacity", "performance standard", "compliance",
        "technical parameter"
    ],
    "DOCUMENTATION": [
        "documents required", "supporting documents",
        "documentary evidence", "upload documents",
        "certificate submission"
    ]
}


def extract_evidence(file_path, category, keywords):
    if not file_path.exists():
        print(f"Missing file: {file_path}")
        return []

    text = file_path.read_text(encoding="utf-8", errors="replace")
    pages = re.split(r"--- PAGE (\d+) ---", text)

    evidence = []

    for index in range(1, len(pages), 2):
        page_number = int(pages[index])
        page_text = pages[index + 1]

        paragraphs = re.split(r"\n\s*\n", page_text)

        for paragraph in paragraphs:
            clean_text = " ".join(paragraph.split())

            if not clean_text:
                continue

            matched = [
                keyword for keyword in keywords
                if keyword.lower() in clean_text.lower()
            ]

            if matched:
                evidence.append({
                    "category": category,
                    "page": page_number,
                    "matched_keywords": matched,
                    "context": clean_text[:1200]
                })

    return evidence


def analyze_tender(tender_id):
    original_file = ORIGINAL_DIR / f"{tender_id}_original.txt"
    revised_file = REVISED_DIR / f"{tender_id}_revised.txt"

    results = []

    for category, keywords in KEYWORDS.items():
        original_evidence = extract_evidence(
            original_file, category, keywords
        )

        revised_evidence = extract_evidence(
            revised_file, category, keywords
        )

        if revised_evidence:
            status = "CORRIGENDUM_MENTIONS_CATEGORY_REVIEW_REQUIRED"
        else:
            status = "NOT_FOUND_IN_CORRIGENDUM_TEXT"

        results.append({
            "category": category,
            "status": status,
            "original_evidence": original_evidence,
            "revised_evidence": revised_evidence,
            "warning": (
                "Keyword matches are candidates only. "
                "They do not prove that a requirement changed. "
                "Compare the original and revised evidence manually."
            )
        })

        print(f"{category}: {status}")
        print("  Original evidence:", len(original_evidence))
        print("  Revised evidence:", len(revised_evidence))

    report = {
        "tender_id": tender_id,
        "analysis_type": "REQUIREMENT_CHANGE_CANDIDATE_DETECTION",
        "categories": results
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    output_file = OUTPUT_DIR / (
        f"{tender_id}_requirement_candidates.json"
    )

    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(report, file, indent=4, ensure_ascii=False)

    print("Saved:", output_file)


def main():
    tender_ids = sorted(
        path.name.replace("_original.txt", "")
        for path in ORIGINAL_DIR.glob("*_original.txt")
    )

    if not tender_ids:
        print("No original extracted text files found.")
        return

    for tender_id in tender_ids:
        print("\n" + "=" * 45)
        print("Tender:", tender_id)
        print("=" * 45)
        analyze_tender(tender_id)

    print("\nRequirement candidate detection completed.")
    print("Tenders processed:", len(tender_ids))


if __name__ == "__main__":
    main()
