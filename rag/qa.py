"""S4 问答编排：权限过滤检索 -> 生成回答 -> 结构化引用。"""
import time

from .generator import generate_answer
from .retriever import retrieve


def answer_question(question: str, course_id: int, student_id: int):
    started = time.perf_counter()
    hits, visible_ids = retrieve(question, course_id, student_id)
    generated = generate_answer(
        question, hits, has_indexed_materials=bool(visible_ids)
    )

    citations = [
        {
            "index": index,
            "material_id": hit["material_id"],
            "title": hit["title"],
            "original_name": hit["original_name"],
            "chunk_no": hit["chunk_no"] + 1,
            "visibility": hit["visibility"],
            "owner_name": hit["owner_name"],
            "course_name": hit["course_name"],
            "course_code": hit["course_code"],
            "snippet": hit["snippet"],
            "distance": round(hit["distance"], 4) if hit["distance"] is not None else None,
        }
        for index, hit in enumerate(hits, start=1)
    ]

    return {
        "question": question,
        "answer": generated["answer"],
        "mode": generated["mode"],
        "model": generated["model"],
        "note": generated["note"],
        "citations": citations,
        "hits": hits,
        "visible_count": len(visible_ids),
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }
