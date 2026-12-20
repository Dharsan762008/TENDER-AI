
import sys
from pathlib import Path
from sentence_transformers import SentenceTransformer

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "src"))

from advanced_clause_comparator import compare_documents
from semantic_clause_matcher import MODEL_NAME

original_clauses = [
    {
        "text": "The supplier must submit a valid ISO 9001 certification.",
        "page": 3
    }
]

revised_clauses = [
    {
        "text": "The supplier must submit a valid ISO 9001 certification.",
        "page": 1
    }
]

print("=" * 60)
print("TENDER AI - UNCHANGED CLAUSE TEST")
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
    print("Similarity:", record.get("similarity_score"))
    print("Reason:", record["reason"])

unchanged_count = sum(
    1 for record in results
    if record["change_status"] == "UNCHANGED"
)

if unchanged_count == 1:
    print("\nUNCHANGED CLAUSE TEST: PASSED")
else:
    print("\nUNCHANGED CLAUSE TEST: FAILED")
    print("Expected 1 UNCHANGED record, found:", unchanged_count)
