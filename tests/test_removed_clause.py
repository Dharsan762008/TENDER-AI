
import sys
from pathlib import Path
from sentence_transformers import SentenceTransformer

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "src"))

from advanced_clause_comparator import compare_documents
from semantic_clause_matcher import MODEL_NAME

original_clauses = [
    {
        "text": "Clause 5.2: The supplier must submit a valid ISO certification.",
        "page": 3
    }
]

revised_clauses = [
    {
        "text": "Clause 5.2 is hereby deleted.",
        "page": 1
    }
]

print("=" * 60)
print("TENDER AI - REMOVED CLAUSE TEST")
print("=" * 60)

print("\nLoading semantic model...")
model = SentenceTransformer(MODEL_NAME)

results = compare_documents(model, original_clauses, revised_clauses)

print("\nTEST RESULTS")

for record in results:
    print("\nStatus:", record["change_status"])
    print("Original page:", record["original_page"])
    print("Revised page:", record["revised_page"])
    print("Original:", record["original_text"])
    print("Revised:", record["revised_text"])
    print("Reason:", record["reason"])

removed_count = sum(
    1 for record in results
    if record["change_status"] == "REMOVED"
)

if removed_count == 1:
    print("\nREMOVED CLAUSE TEST: PASSED")
else:
    print("\nREMOVED CLAUSE TEST: FAILED")
    print("Expected 1 REMOVED record, found:", removed_count)
