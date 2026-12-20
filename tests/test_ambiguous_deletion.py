
import sys
from pathlib import Path
from sentence_transformers import SentenceTransformer

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "src"))

from advanced_clause_comparator import compare_documents
from semantic_clause_matcher import MODEL_NAME

original_clauses = [
    {
        "text": "Clause 5.2: The supplier must submit ISO certification.",
        "page": 3
    },
    {
        "text": "Clause 5.2: The supplier must submit financial statements.",
        "page": 5
    }
]

revised_clauses = [
    {
        "text": "Clause 5.2 is hereby deleted.",
        "page": 1
    }
]

print("=" * 60)
print("TENDER AI - AMBIGUOUS DELETION TEST")
print("=" * 60)

print("\nLoading semantic model...")
model = SentenceTransformer(MODEL_NAME)

results = compare_documents(model, original_clauses, revised_clauses)

print("\nTEST RESULTS")

for record in results:
    print("\nStatus:", record["change_status"])
    print("Original:", record["original_text"])
    print("Revised:", record["revised_text"])
    print("Reason:", record["reason"])

manual_count = sum(
    1 for record in results
    if record["change_status"] == "REQUIRES_MANUAL_REVIEW"
)

removed_count = sum(
    1 for record in results
    if record["change_status"] == "REMOVED"
)

if manual_count == 1 and removed_count == 0:
    print("\nAMBIGUOUS DELETION TEST: PASSED")
else:
    print("\nAMBIGUOUS DELETION TEST: FAILED")
    print("Manual review records:", manual_count)
    print("Removed records:", removed_count)
