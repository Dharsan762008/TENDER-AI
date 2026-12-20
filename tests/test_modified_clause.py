import sys
from pathlib import Path
from sentence_transformers import SentenceTransformer

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "src"))

from advanced_clause_comparator import compare_documents
from semantic_clause_matcher import MODEL_NAME

original_clauses = [
    {
        "text": "The supplier must submit a turnover certificate of 50 lakh rupees.",
        "page": 3
    }
]

revised_clauses = [
    {
        "text": "The supplier must submit a turnover certificate of 75 lakh rupees.",
        "page": 1
    }
]

print("=" * 60)
print("TENDER AI - MODIFIED CLAUSE TEST")
print("=" * 60)

print("\nLoading semantic model...")
model = SentenceTransformer(MODEL_NAME)

results = compare_documents(model, original_clauses, revised_clauses)

print("\nTEST RESULTS")

for record in results:
    print("\nStatus:", record["change_status"])
    print("Original:", record["original_text"])
    print("Revised:", record["revised_text"])
    print("Similarity:", record.get("similarity_score"))
    print("Reason:", record["reason"])

modified_count = sum(
    1 for record in results
    if record["change_status"] == "MODIFIED"
)

if modified_count == 1:
    print("\nMODIFIED CLAUSE TEST: PASSED")
else:
    print("\nMODIFIED CLAUSE TEST: FAILED")
    print("Expected 1 MODIFIED record, found:", modified_count)
