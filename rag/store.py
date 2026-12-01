from langchain_core.documents import Document
from langchain_ollama import OllamaEmbeddings
from langchain_chroma import Chroma


class Store:

    def __init__(
        self,
        collection_name: str,
        embedding_model: str = "mxbai-embed-large:latest",
        persist_directory: str = "./chroma_db",
    ):

        if not collection_name:
            raise ValueError("Collection name cannot be empty")

        self.collection_name = collection_name

        self.embeddings = OllamaEmbeddings(
            model=embedding_model
        )

        self.store = Chroma(
            collection_name=collection_name,
            embedding_function=self.embeddings,
            persist_directory=persist_directory,
        )

    def add(
        self,
        documents: list[Document],
        ids: list[str],
    ) -> int:

        if not documents:
            return 0

        if len(documents) != len(ids):
            raise ValueError(
                "Documents and IDs must have the same length"
            )

        self.store.add_documents(
            documents=documents,
            ids=ids,
        )

        return len(documents)

    def get(self, ids: list[str]) -> list[Document]:

        if not ids:
            return []

        result = self.store.get(ids=ids)

        return [
            Document(
                page_content=content,
                metadata=metadata,
            )
            for content, metadata in zip(
                result["documents"],
                result["metadatas"],
                strict=True,
            )
        ]

    def delete(self, ids: list[str]) -> None:

        if not ids:
            return

        self.store.delete(ids=ids)

    def search(
        self,
        query: str,
        k: int = 5,
    ) -> list[Document]:

        return self.store.similarity_search(
            query=query,
            k=k,
        )

    def search_with_scores(
        self,
        query: str,
        k: int = 5,
    ) -> list[tuple[Document, float]]:

        return self.store.similarity_search_with_score(
            query=query,
            k=k,
        )

    def get_all_ids(self) -> list[str]:

        return self.store.get()["ids"]
