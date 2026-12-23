"""Embedding models. Claude has no embeddings API, so this is a separate, swappable choice."""

from langchain_core.embeddings import Embeddings

from ..config import Settings


class LocalOnnxEmbeddings(Embeddings):
    """all-MiniLM-L6-v2 run locally through ONNX Runtime (Chroma's default model).

    No API key is needed and document text never leaves the machine. The model
    (~80 MB) is downloaded to ~/.cache/chroma on first use.
    """

    def __init__(self) -> None:
        from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2

        self._fn = ONNXMiniLM_L6_V2()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return [[float(x) for x in vector] for vector in self._fn(list(texts))]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


def build_embeddings(settings: Settings) -> Embeddings:
    if settings.embedding_provider == "local_onnx":
        return LocalOnnxEmbeddings()
    raise ValueError(f"Unknown embedding provider: {settings.embedding_provider}")
