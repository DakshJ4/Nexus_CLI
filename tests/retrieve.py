from rag.store import Store
store = Store(collection_name="ostool")
results = store.search(
    query="Which tool can read files?",
    k=3
)
print (f"Found {len(results)} results:")
for doc in results:
    print(f"Content: {doc.page_content}")
    print(f"Metadata: {doc.metadata}")
    print("\n\n")
    