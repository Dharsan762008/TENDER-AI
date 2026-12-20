
from pathlib import Path
import subprocess
import sys

BASE_DIR = Path(__file__).resolve().parent.parent

PIPELINE = [
    ("Semantic Clause Matching", "semantic_clause_matcher.py"),
    ("Field Value Comparison", "field_value_comparator.py"),
    ("Date Change Evaluation", "date_change_evaluation.py"),
    ("Change Direction Analysis", "change_direction_analyzer.py"),
    ("Supplier Impact Analysis", "supplier_impact_analyzer.py"),
    ("AI Intelligence Integration", "ai_intelligence_integrator.py")
]


def main():

    print("=" * 70)
    print("TENDER AI - END-TO-END AI PIPELINE")
    print("=" * 70)

    total = len(PIPELINE)

    for index, (stage_name, script_name) in enumerate(PIPELINE, start=1):

        script_path = BASE_DIR / "src" / script_name

        print("\n" + "=" * 70)
        print(f"STAGE {index}/{total}: {stage_name}")
        print("=" * 70)

        if not script_path.exists():
            print(f"ERROR: Script not found: {script_path}")
            print("Pipeline stopped.")
            return 1

        result = subprocess.run(
            [sys.executable, str(script_path)],
            cwd=BASE_DIR
        )

        if result.returncode != 0:
            print(f"\nFAILED: {stage_name}")
            print("Pipeline stopped to prevent incomplete outputs.")
            return result.returncode

        print(f"\nCOMPLETED: {stage_name}")

    print("\n" + "=" * 70)
    print("END-TO-END AI PIPELINE COMPLETED")
    print("=" * 70)

    print("All six stages executed successfully.")
    print("Final report:")
    print(
        BASE_DIR
        / "data"
        / "processed"
        / "changes"
        / "ai_intelligence_report.json"
    )

    print("\nNote: This pipeline combines semantic matching and")
    print("rule-based analysis. Human verification is still required.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
