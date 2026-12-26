"""Small meaning-search model, run on the processor so that the graphics memory stays free."""

from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort
from numpy.typing import NDArray
from tokenizers import Tokenizer

MODEL = "granite-embed-small"  # its folder; raise READING in library.py when this changes
MAX_TOKENS = 512
BATCH = 16


class Embedder:
    def __init__(self, folder: Path) -> None:
        self._tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json")).compile()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 6
        ort.disable_telemetry_events()  # official Windows builds have it on
        self._session = ort.InferenceSession(
            str(next(folder.glob("*.onnx"))), options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {item.name for item in self._session.get_inputs()}

    def encode(self, texts: list[str]) -> NDArray[np.float32]:
        """Return one unit vector for each text."""
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        rows: list[NDArray[np.float32]] = [np.zeros(0, np.float32)] * len(texts)
        for at in range(0, len(order), BATCH):
            chunk = order[at : at + BATCH]
            # Clauses are short. Cutting the end of a rare long one also drops its end marker,
            # which a model that reads only the first token does not need.
            encoded = [list(self._tokenizer.encode(texts[i]).ids)[:MAX_TOKENS] for i in chunk]
            width = max(map(len, encoded))
            ids = np.zeros((len(chunk), width), np.int64)
            mask = np.zeros_like(ids)
            for row, tokens in enumerate(encoded):
                ids[row, : len(tokens)] = tokens
                mask[row, : len(tokens)] = 1
            feed = {"input_ids": ids, "attention_mask": mask, "token_type_ids": ids * 0}
            output = self._session.run(None, {k: v for k, v in feed.items() if k in self._inputs})[
                0
            ]
            vectors = np.asarray(output, np.float32)
            if vectors.ndim == 3:
                vectors = vectors[:, 0]  # this model family uses the first token
            vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
            for row, i in enumerate(chunk):
                rows[i] = vectors[row]
        return np.stack(rows)


@lru_cache(maxsize=1)
def load_embedder(folder: Path) -> Embedder | None:
    """Return None when the model is not installed. Keyword search still works."""
    return Embedder(folder) if (folder / "tokenizer.json").exists() else None
