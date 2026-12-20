
from pathlib import Path
import json
import csv

BASE_DIR = Path(__file__).resolve().parent.parent

PREDICTION_FILE = BASE_DIR / "data" / "processed" / "changes" / "field_value_comparison.json"
ANNOTATION_FILE = BASE_DIR / "data" / "annotations" / "tender_changes.csv"

OUTPUT_DIR = BASE_DIR / "data" / "processed" / "changes"
JSON_OUTPUT = OUTPUT_DIR / "date_change_evaluation.json"
CSV_OUTPUT = OUTPUT_DIR / "date_change_evaluation.csv"


def normalize(value):
    if value is None:
        return ""
    return str(value).replace("\ufeff", "").strip().upper()


def calculate_metrics(tp, fp, fn, tn):
    precision = tp / (tp + fp) if tp + fp else 0
    recall = tp / (tp + fn) if tp + fn else 0
    accuracy = (
        (tp + tn) / (tp + tn + fp + fn)
        if tp + tn + fp + fn else 0
    )
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall else 0
    )

    return {
        "accuracy": round(accuracy, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1_score": round(f1, 4)
    }


def load_annotations():
    with open(
        ANNOTATION_FILE,
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as file:

        # Ignore blank lines before reading the CSV header.
        valid_lines = [line for line in file if line.strip()]

    reader = csv.DictReader(valid_lines)

    if not reader.fieldnames:
        raise ValueError("CSV headers could not be read.")

    reader.fieldnames = [
        normalize(name).lower() for name in reader.fieldnames
    ]

    required = {"tender_id", "category", "change_type"}

    if not required.issubset(set(reader.fieldnames)):
        raise ValueError(
            f"Missing required columns. Found: {reader.fieldnames}"
        )

    return list(reader)


def main():
    print("=" * 65)
    print("TENDER AI - DATE CHANGE EVALUATION")
    print("=" * 65)

    if not PREDICTION_FILE.exists():
        print("ERROR: Prediction file not found.")
        return

    if not ANNOTATION_FILE.exists():
        print("ERROR: Annotation file not found.")
        return

    with open(PREDICTION_FILE, "r", encoding="utf-8") as file:
        predictions = json.load(file)

    annotations = load_annotations()

    print("\nPrediction records:", len(predictions))
    print("Annotation records:", len(annotations))

    manual_deadlines = {}

    for item in annotations:
        tender_id = normalize(item.get("tender_id"))
        category = normalize(item.get("category"))

        if tender_id and category == "DEADLINE":
            manual_deadlines[tender_id] = item

    print("Manual Deadline records:", len(manual_deadlines))

    results = []
    tp = fp = fn = tn = 0

    for prediction in predictions:
        tender_id = normalize(prediction.get("tender_id"))
        manual = manual_deadlines.get(tender_id)

        if manual is None:
            print("WARNING: No manual annotation for:", tender_id)
            continue

        predicted_changed = (
            normalize(prediction.get("change_status")) == "MODIFIED"
        )

        actual_changed = (
            normalize(manual.get("change_type")) == "MODIFIED"
        )

        if predicted_changed and actual_changed:
            evaluation = "TRUE_POSITIVE"
            tp += 1
        elif predicted_changed and not actual_changed:
            evaluation = "FALSE_POSITIVE"
            fp += 1
        elif not predicted_changed and actual_changed:
            evaluation = "FALSE_NEGATIVE"
            fn += 1
        else:
            evaluation = "TRUE_NEGATIVE"
            tn += 1

        results.append({
            "tender_id": tender_id,
            "predicted_status": prediction.get("change_status"),
            "actual_status": manual.get("change_type"),
            "evaluation": evaluation
        })

    metrics = calculate_metrics(tp, fp, fn, tn)

    summary = {
        "records_evaluated": len(results),
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "true_negative": tn,
        **metrics,
        "evaluation_scope": "Manually annotated Deadline records only"
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    with open(JSON_OUTPUT, "w", encoding="utf-8") as file:
        json.dump(
            {"summary": summary, "results": results},
            file,
            indent=4
        )

    with open(
        CSV_OUTPUT,
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:
        if results:
            writer = csv.DictWriter(
                file,
                fieldnames=list(results[0].keys())
            )
            writer.writeheader()
            writer.writerows(results)

    print("\nTENDER-WISE RESULTS")

    for item in results:
        print(
            item["tender_id"],
            "| Predicted:", item["predicted_status"],
            "| Actual:", item["actual_status"],
            "|", item["evaluation"]
        )

    print("\n" + "=" * 65)
    print("EVALUATION SUMMARY")
    print("=" * 65)

    for key, value in summary.items():
        print(f"{key}: {value}")

    print("\nJSON:", JSON_OUTPUT)
    print("CSV:", CSV_OUTPUT)

    print("\nNote: Evaluation covers only manually annotated Deadline records.")
    print("Five matching records are not enough to establish general accuracy.")

    print("\nEvaluation completed!")


if __name__ == "__main__":
    main()
