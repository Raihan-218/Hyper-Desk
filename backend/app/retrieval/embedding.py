"""Turn text into vectors with a small model that runs on this computer."""

from functools import lru_cache
from threading import Lock
from typing import TYPE_CHECKING

from app.config import get_settings

if TYPE_CHECKING:
    from fastembed import TextEmbedding

# Changing the model means embedding every document again, and a migration if the length of its
# vectors isn't EMBEDDING_DIMENSIONS in models.py.
MODEL = "BAAI/bge-small-en-v1.5"
# The model was trained with this in front of short questions. Passages don't get a prefix.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
BATCH = 8  # the library's default of 256 uses far more memory and isn't faster on a CPU

_loading = Lock()


@lru_cache
def _load() -> "TextEmbedding":
    # Imported here because it takes a second and 60 MB, and many processes never need it.
    from fastembed import TextEmbedding

    return TextEmbedding(MODEL, cache_dir=get_settings().model_cache_dir)


def _model() -> "TextEmbedding":
    with _loading:  # two first requests at once would otherwise load it twice
        return _load()


def embed_passages(texts: list[str]) -> list[list[float]]:
    return [vector.tolist() for vector in _model().embed(texts, batch_size=BATCH)]


def embed_query(text: str) -> list[float]:
    return next(iter(_model().embed([QUERY_PREFIX + text]))).tolist()
