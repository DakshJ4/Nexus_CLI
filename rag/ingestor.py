
import hashlib

from pydantic import BaseModel
from langchain_core.documents import Document

from utils.json_loader import JsonLoader
from utils.text_creator import text_creator

from .store import Store


class Ingestor[T: BaseModel]:

    def __init__(
        self,
        model_type: type[T],
        source: str,
    ):

        if not source:
            raise ValueError("Source cannot be empty")

        self.model_type = model_type
        self.source = source
        self.store = Store(
            collection_name=model_type.__name__.lower(),
        )

    def _load_documents(self) -> list[T]:

        return JsonLoader[T](
            model=self.model_type,
            file_path=self.source,
        ).load()

    def _create_documents(
        self,
        raw_documents: list[T],
    ) -> list[Document]:

        documents = []

        for doc in raw_documents:

            content = text_creator(doc)

            documents.append(
                Document(
                    page_content=content,
                    metadata={
                        "source": self.source,
                        "collection_name": self.store.collection_name,
                        "domain": getattr(doc, "tool", "unknown"),
                    }
                )
            )

        return documents

    def _generate_ids(
        self,
        raw_documents: list[T],
    ) -> list[str]:

        ids = []

        for doc in raw_documents:

            identity = getattr(doc, "function", None)

            if not identity:
                raise ValueError(
                    f"Document {doc!r} has no valid function identifier"
                )

            document_id = hashlib.sha256(
                f"{self.source}:{identity}".encode("utf-8")
            ).hexdigest()

            ids.append(document_id)

        if len(ids) != len(set(ids)):
            raise ValueError(
                "Duplicate document identities found in source"
            )

        return ids

    def ingest(self) -> int:

        raw_documents = self._load_documents()

        if not raw_documents:
            return 0

        documents = self._create_documents(raw_documents)

        ids = self._generate_ids(raw_documents)

        return self.store.add(
            documents=documents,
            ids=ids,
        )
