"""文本切块：按标点尽量断句，块间保留重叠，便于后续向量检索。"""
import re

_ENDINGS = ("。", "！", "？", "；", "\n", ".", "!", "?")


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_text(text: str, size: int = 300, overlap: int = 100) -> list[str]:
    if size <= 0:
        raise ValueError("chunk_size 必须大于 0")
    if overlap < 0 or overlap >= size:
        raise ValueError("overlap 必须满足 0 <= overlap < chunk_size")

    text = normalize(text)
    if not text:
        return []

    chunks: list[str] = []
    start = 0
    length = len(text)

    while start < length:
        end = min(start + size, length)
        if end < length:
            window = text[start:end]
            best = max(window.rfind(ch) for ch in _ENDINGS)
            if best >= int(size * 0.6):
                end = start + best + 1

        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= length:
            break
        start = max(end - overlap, start + 1)

    return chunks
