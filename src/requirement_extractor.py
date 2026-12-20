
from pathlib import Path
import json
import re

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_DIR = BASE_DIR / "data" / "processed" / "clauses"
OUTPUT_DIR = BASE_DIR / "data" / "processed" / "requirements"
CONSIGNEE_OUTPUT_DIR = BASE_DIR / "data" / "processed" / "consignee_quantities"
ORIGINAL_TEXT_DIR = BASE_DIR / "data" / "processed" / "original_text"
ORIGINAL_TEXT_DIR = BASE_DIR / "data" / "processed" / "original"


# Requirement patterns
REQUIREMENT_PATTERNS = {
        "turnover": [
        (
            "annual_turnover",
            r"(?:minimum\s+average\s+annual\s+turnover|minimum\s+annual\s+turnover|annual\s+turnover\s+of\s+the\s+bidder)\s*"
            r"(?:\([^)]*\)\s*){0,2}"
            r".{0,60}?\d[\d,]*(?:\.\d+)?\s*(?:Lakh|Lakhs|Crore|Crores)"
        )
    ],

    "emd": [
        ("emd_amount", r"(?:EMD|earnest\s+money\s+deposit).{0,120}")
    ],

        "experience": [
        (
            "experience_requirement",
            r"(?:years?\s+of\s+(?:past\s+)?experience\s+(?:required|for)|past\s+experience\s+of\s+similar\s+services|past\s+performance\s*[:\-]?).{0,120}"
        )
    ],

    "pre_bid": [
        ("pre_bid_details", r"pre[- ]bid.{0,150}")
    ],

    "deadline": [
        ("bid_deadline", r"(?:bid\s+end\s+date|submission\s+deadline|last\s+date\s+of\s+submission|bid\s+submission).{0,150}"),
        ("bid_opening_date", r"bid\s+opening\s+date.{0,100}")
    ],

            "certificate": [
        (
            "certificate_requirement",
            r"(?:OEM\s+Authorization\s+Certificate|(?:certificate\s+from\s+the\s+(?:Chartered\s+Accountant|Cost\s+Accountant|OEM)|certificates?\s+like\s+CRAC).{0,120})"
        )
    ],

                    "eligibility": [
        (
            "eligibility_requirement",
            r"(?:MSE\s+Relaxation\s+for\s+Years\s+of\s+Experience\s+and\s+Turnover|Startup\s+Relaxation\s+for\s+Years\s+of\s+Experience\s+and\s+Turnover|land\s+border\s+with\s+India).{0,120}"
        )
    ],

            "experience": [
        (
            "experience_requirement",
            r"(?:years?\s+of\s+past\s+experience\s+required|past\s+performance\s*:\s*the\s+bidder|past\s+experience\s+of\s+similar\s+services\s*:).{0,120}"
        )
    ],

    "documents": [
        ("document_requirement", r"(?:required\s+documents|supporting\s+documents|documents\s+to\s+be\s+submitted|documentary\s+evidence|PAN\s+card|GST\s+certificate|OEM\s+authorization).{0,120}")
    ],

    "quantity": [
    (
        "product_quantity",
        r"(?:\b(?:total\s+quantity|total\s+qty|qty)\s*[:\-]?\s*\d[\d,]*|\bproject\s*/?\s*lumpsum\s+based\b.{0,80})"
    )
],

        "delivery": [
        (
            "delivery_period",
            r"(?:delivery\s+period\s+of\s+quantity\s+shall|delivery\s+period\s+shall|delivery\s+shall\s+be\s+completed|delivery\s+within\s+\d+\s+days).{0,120}"
        )
    ],

        "warranty": [
        (
            "warranty_requirement",
            r"(?:warranty\s+period|warranty\s+certificates?|warranty\s+shall|warranty\s+of\s+the\s+supplied|CAMC\s+period|comprehensive\s+annual\s+maintenance\s+period).{0,120}"
        )
    ],

    "technical": [
        ("technical_requirement", r"(?:technical\s+specification|local\s+content|Class-I\s+local\s+supplier|Class-II\s+local\s+supplier).{0,120}")
    ],

    "financial": [
        ("financial_requirement", r"(?:estimated\s+bid\s+value|ePBG|performance\s+security|payment\s+terms).{0,120}")
    ]
}

def extract_structured_values(requirement_type, value):
    structured = {}

    if requirement_type in ["deadline", "pre_bid"]:
        dates = list(dict.fromkeys(
            re.findall(
                r"\b\d{2}[-/]\d{2}[-/]\d{4}\b", value
            )
        ))

        time_matches = re.findall(
            r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?\b",
            value,
            re.IGNORECASE
        )

        times = []

        range_match = re.search(
            r"\b(\d{1,2}):(\d{2})\s*[–-]\s*\d{1,2}:\d{2}\s*(AM|PM)\b",
            value,
            re.IGNORECASE
        )

        for hour, minute, second, period in time_matches:

            if (
                not period
                and range_match
                and hour == range_match.group(1)
                and minute == range_match.group(2)
            ):
                period = range_match.group(3)

            h = int(hour)

            if period:
                period = period.upper()

                if period == "PM" and h != 12:
                    h += 12
                elif period == "AM" and h == 12:
                    h = 0

            formatted = f"{h:02d}:{minute}"

            if second:
                formatted += f":{second}"

            if formatted not in times:
                times.append(formatted)

        if dates:
            structured["dates"] = dates

        if times:
            structured["times"] = times

    if requirement_type in ["emd", "turnover", "financial"]:
        amount_match = re.search(
            r"(?:EMD Amount|Earnest Money Deposit|Minimum Average Annual Turnover|Annual Turnover|Turnover)"
            r".{0,100}?(\d[\d,]*(?:\.\d+)?\s*(?:Lakh|Lakhs|Crore|Crores)|\d[\d,]{3,})",
            value,
            re.IGNORECASE
        )

        if amount_match:
            structured["amount"] = amount_match.group(1).strip()

    if requirement_type == "quantity":
        quantity_match = re.search(
            r"\b(?:total\s+quantity|quantity)\b\s*[:\-]?\s*(\d[\d,]*)",
            value,
            re.IGNORECASE
        )

        if quantity_match:
            trailing_text = value[quantity_match.end():quantity_match.end() + 150]

            is_delivery_days = re.search(
                r"delivery\s+days",
                trailing_text,
                re.IGNORECASE
            )

            is_page_number = re.match(
                r"\s*/\s*\d+\b",
                trailing_text
            )

            is_serial_number = re.search(
                r"S\.?\s*N\.?\s*o\.?",
                trailing_text,
                re.IGNORECASE
            )

            if not any([
                is_delivery_days,
                is_page_number,
                is_serial_number
            ]):
                structured["quantity"] = quantity_match.group(1).strip()

        if (
            "quantity" not in structured
            and re.search(r"lumpsum\s+based", value, re.IGNORECASE)
        ):
            structured["quantity_status"] = "N/A (Lumpsum Based)"
    return structured

def get_requirement_category(requirement_type):

    category_mapping = {
        "deadline": "Deadline",
        "pre_bid": "Deadline",
        "turnover": "Financial",
        "emd": "Financial",
        "financial": "Financial",
        "eligibility": "Eligibility",
        "certificate": "Documentation",
        "documents": "Documentation",
        "quantity": "Technical",
        "delivery": "Technical",
        "warranty": "Technical",
        "technical": "Technical",
        "experience": "Eligibility"
    }

    return category_mapping.get(requirement_type, "General")

def extract_requirements(clause):

    text = clause.get("text", "")

    if not text:
        return []

    found = []
    seen = set()

    for requirement_type, patterns in REQUIREMENT_PATTERNS.items():

        for field, pattern in patterns:

            matches = re.finditer(
                pattern,
                text,
                re.IGNORECASE
            )

            for match in matches:

                value = match.group().strip()

                if not value:
                    continue

                key = (
                    requirement_type,
                    field,
                    value.casefold(),
                    clause.get("page")
                )

                if key in seen:
                    continue

                seen.add(key)

                found.append({
                    "type": requirement_type,
                    "value": value,
                    "page": clause.get("page"),
                    "category": get_requirement_category(requirement_type),
                    "structured_values": extract_structured_values(requirement_type, value),
                    "field": field
                })

    return found


def extract_consignee_quantities(page_text):

    records = []

    # Find consignee table sections
    sections = re.split(
        r"Consignees/Reporting Officer and Quantity",
        page_text,
        flags=re.IGNORECASE
    )

    for section in sections[1:]:

        lines = [
    line.strip()
    for line in section.splitlines()
    if line.strip()
    and not re.match(r"^---\s*PAGE\s+\d+\s*---$", line.strip(), re.IGNORECASE)
    and not re.fullmatch(r"\d+\s*/\s*\d+", line.strip())
]

        # Stop before unrelated tender sections
        for stop_text in [
            "Buyer Added Bid Specific Terms",
            "Technical Specifications",
        ]:
            for index, line in enumerate(lines):
                if stop_text.casefold() in line.casefold():
                    lines = lines[:index]
                    break

        # Find serial number and consignee details
        i = 0

        while i < len(lines):

            if not re.fullmatch(r"\d+", lines[i]):
                i += 1
                continue

            serial_number = lines[i]
            i += 1

            if i >= len(lines):
                break

            consignee_parts = [lines[i]]
            i += 1

            while i < len(lines):
                if re.match(r"^\d{6}\s*,?", lines[i]):
                    break

                if re.search(
                    r"Project\s*/?\s*Lumpsum",
                    " ".join(lines[i:i+3]),
                    re.IGNORECASE
                ):
                    break

                consignee_parts.append(lines[i])
                i += 1

            consignee = " ".join(consignee_parts)

            address_lines = []
            while i < len(lines):
                if re.fullmatch(r"\d[\d,]*", lines[i]):
                    break

                if (
                    re.search(r"Additional Requirement", lines[i], re.IGNORECASE)
                    or re.fullmatch(r"Project\s*/?", lines[i], re.IGNORECASE)
                    or re.fullmatch(r"Lumpsum", lines[i], re.IGNORECASE)
                    or re.fullmatch(r"Based", lines[i], re.IGNORECASE)
                    ):
                    break

                address_lines.append(lines[i])
                i += 1

            address = " ".join(address_lines)

            quantity = None
            delivery_days = None
            quantity_status = None
            resource_count = None
            description_lines = []

            if i < len(lines):

                if re.search(
                    r"Project\s*/?\s*Lumpsum",
                    " ".join(lines[i:i+3]),
                    re.IGNORECASE
                ):
                    quantity_status = "N/A (Lumpsum Based)"

                    lumpsum_text = " ".join(lines[i:i+6])
                    resource_match = re.search(
                        r"Number of\s+Resources\s*:\s*(\d+)",
                        lumpsum_text,
                        re.IGNORECASE
                    )

                    if resource_match:
                        resource_count = resource_match.group(1)

                    i += 5

                elif re.fullmatch(r"[\d,]+", lines[i]):
                    quantity = lines[i].replace(",", "")
                    i += 1

                    if i < len(lines) and re.fullmatch(
                        r"\d+",
                        lines[i]
                    ):
                        delivery_days = lines[i]
                        i += 1

            while i < len(lines):

                if re.search(
                    r"Minimum\s+\d+%|Local Content|Technical Specifications|Specification Document|BOQ Detail Document|Buyer Added Bid Specific Terms",
                    lines[i],
                    re.IGNORECASE
                ):
                    break

                description_lines.append(lines[i])
                i += 1

            product_description = " ".join(description_lines).strip() or None
            if product_description and re.fullmatch(
                r"Resources\s*:\s*\d+",
                product_description,
                re.IGNORECASE
            ):
                product_description = None
            if product_description and re.fullmatch(
                r"\d+\s*/\s*\d+",
                product_description
            ):
                product_description = None

            if consignee and (
                quantity
                or quantity_status
            ):
                records.append({
                    "serial_number": serial_number,
                    "consignee": consignee,
                    "address": address,
                    "quantity": quantity,
                    "delivery_days": delivery_days,
                    "product_description": product_description,
                    "quantity_status": quantity_status,
                    "resource_count": resource_count
                })

    return records


def process_documents():

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    CONSIGNEE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    total = 0

    for file in sorted(INPUT_DIR.glob("*_clauses.json")):

        with open(file, "r", encoding="utf-8") as f:
            clauses = json.load(f)

        requirements = []

        for clause in clauses:
            requirements.extend(
                extract_requirements(clause)
            )

        output_file = OUTPUT_DIR / (
            f"{file.stem.replace('_clauses', '')}_requirements.json"
        )

        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(
                requirements,
                f,
                indent=4,
                ensure_ascii=False
            )

        total += len(requirements)

        print(f"\nDocument: {file.name}")
        print(f"Requirements found: {len(requirements)}")

    total_consignee_records = 0

    for text_file in sorted(
        ORIGINAL_TEXT_DIR.glob("*_original.txt")
    ):

        page_text = text_file.read_text(encoding="utf-8")

        consignee_records = extract_consignee_quantities(
            page_text
        )

        output_file = CONSIGNEE_OUTPUT_DIR / (
            f"{text_file.stem}_consignee_quantities.json"
        )

        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(
                consignee_records,
                f,
                indent=4,
                ensure_ascii=False
            )

        total_consignee_records += len(consignee_records)

        print(f"\nConsignee document: {text_file.name}")
        print(f"Consignee records: {len(consignee_records)}")

    print(f"\nTotal consignee records: {total_consignee_records}")

    print("\nRequirement extraction completed!")
    print(f"Total requirements: {total}")


if __name__ == "__main__":
    process_documents()
