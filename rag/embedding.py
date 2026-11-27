"""BGE-small-zh-v1.5 编码器（CPU，进程内单例）。"""
import threading

import numpy as np

from config import Config

_model = None
_model_lock = threading.Lock()
_encode_lock = threading.Lock()

QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


def get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from sentence_transformers import SentenceTransformer

                if not Config.EMBED_MODEL_PATH.exists():
                    raise FileNotFoundError(f"找不到本地 BGE 模型：{Config.EMBED_MODEL_PATH}")
                _model = SentenceTransformer(
                    str(Config.EMBED_MODEL_PATH),
                    device="cpu",
                    local_files_only=True,
                )
    return _model


def embed_texts(texts: list[str], batch_size: int = 32) -> np.ndarray:
    model = get_model()
    with _encode_lock:
        vectors = model.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
    if vectors.shape[1] != Config.VECTOR_DIM:
        raise ValueError(f"向量维度异常：{vectors.shape[1]}，预期 {Config.VECTOR_DIM}")
    return vectors


def embed_query(question: str) -> list[float]:
    model = get_model()
    with _encode_lock:
        vector = model.encode(
            [QUERY_INSTRUCTION + question],
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )[0]
    return vector.tolist()
