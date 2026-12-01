from rag.ingestor import Ingestor

from models.os import OsTool

ingestor = Ingestor[OsTool](
    model_type=OsTool,
    source="os.json",
)

count = ingestor.ingest()

print(f"Ingested {count} documents")