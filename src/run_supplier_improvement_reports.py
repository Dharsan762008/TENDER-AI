
import json
from pathlib import Path

from supplier_digital_twin import (
    load_supplier_profile,
    load_tender_requirements,
    evaluate_supplier_for_tender
)
from supplier_improvement_recommender import (
    generate_supplier_improvements
)

BASE_DIR = Path(__file__).resolve().parent.parent

PROFILE_PATH = (
    BASE_DIR / "data" / "supplier_profiles" / "sample_supplier.json"
)

OUTPUT_DIR = (
    BASE_DIR / "data" / "processed" / "supplier_improvements"
)


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    profile = load_supplier_profile(PROFILE_PATH)

    for number in range(1, 6):
        tender_id = f"TENDER_{number:03d}"

        requirements = load_tender_requirements(tender_id)

        evaluation = evaluate_supplier_for_tender(
            profile,
            requirements
        )

        report = generate_supplier_improvements(evaluation)
        report["tender_id"] = tender_id

        output_path = (
            OUTPUT_DIR / f"{tender_id}_supplier_improvements.json"
        )

        with open(output_path, "w", encoding="utf-8") as file:
            json.dump(report, file, indent=4, ensure_ascii=False)

        print(
            f"{tender_id}: "
            f"{report['total_recommendations']} recommendations saved"
        )

    print("\nAll five supplier improvement reports generated.")


if __name__ == "__main__":
    main()
