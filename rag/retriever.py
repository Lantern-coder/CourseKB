"""S4 检索：先算可见 material_id，再做带 where 的向量检索，最后回 MySQL 校验。"""
import re

import pymysql

from config import Config

from .embedding import embed_query
from .vector_store import get_store


def connect():
    return pymysql.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        database=Config.DB_NAME,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )


def visible_material_ids(course_id: int, student_id: int) -> list[int]:
    """当前学生在这门课可见的资料：已选课 + 公共资料 + 自己的私人资料。"""
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT m.id
                FROM materials m
                JOIN enrollments e
                  ON e.course_id = m.course_id
                 AND e.student_id = %s
                 AND e.status = 'enrolled'
                WHERE m.course_id = %s
                  AND m.status = 'active'
                  AND m.index_status = 'indexed'
                  AND (m.owner_id = %s OR m.visibility = 'public')
                ORDER BY m.id
                """,
                (student_id, course_id, student_id),
            )
            return [row["id"] for row in cur.fetchall()]
    finally:
        conn.close()


def _snippet(text: str, limit: int = 220) -> str:
    lines = [
        line.strip()
        for line in (text or "").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    text = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for mark in ("。", "！", "？", "；", "."):
        pos = cut.rfind(mark)
        if pos >= int(limit * 0.6):
            return cut[: pos + 1]
    return cut + "…"


def _hydrate(vector_ids, distances, documents, metadatas, course_id, student_id):
    if not vector_ids:
        return []

    conn = connect()
    try:
        with conn.cursor() as cur:
            placeholders = ",".join(["%s"] * len(vector_ids))
            cur.execute(
                f"""
                SELECT c.vector_id, c.chunk_no, c.content,
                       m.id AS material_id, m.title, m.original_name,
                       m.visibility, m.owner_id,
                       u.display_name AS owner_name,
                       co.name AS course_name, co.code AS course_code
                FROM doc_chunks c
                JOIN materials m ON m.id = c.material_id
                JOIN users u ON u.id = m.owner_id
                JOIN courses co ON co.id = m.course_id
                WHERE c.vector_id IN ({placeholders})
                  AND m.course_id = %s
                  AND m.status = 'active'
                  AND m.index_status = 'indexed'
                  AND (m.owner_id = %s OR m.visibility = 'public')
                  AND EXISTS (
                      SELECT 1 FROM enrollments e
                      WHERE e.course_id = m.course_id
                        AND e.student_id = %s
                        AND e.status = 'enrolled'
                  )
                """,
                tuple(vector_ids) + (course_id, student_id, student_id),
            )
            rows = {row["vector_id"]: row for row in cur.fetchall()}
    finally:
        conn.close()

    hits = []
    seen = set()
    for index, vector_id in enumerate(vector_ids):
        if vector_id in seen:
            continue
        row = rows.get(vector_id)
        if row is None:
            # 向量还在，但资料已删除/权限变化：直接跳过，不让它进入上下文
            continue
        seen.add(vector_id)
        content = row["content"] or (documents[index] if index < len(documents) else "")
        hits.append(
            {
                "vector_id": vector_id,
                "material_id": row["material_id"],
                "title": row["title"],
                "original_name": row["original_name"],
                "visibility": row["visibility"],
                "owner_name": row["owner_name"],
                "course_name": row["course_name"],
                "course_code": row["course_code"],
                "chunk_no": row["chunk_no"],
                "content": content,
                "snippet": _snippet(content),
                "distance": float(distances[index]) if index < len(distances) else None,
            }
        )
    return hits


def _select_hits(hits, top_k: int):
    """过滤低相关片段，并避免单一资料占满整个上下文。"""
    selected = []
    per_material = {}
    max_distance = Config.RAG_MAX_DISTANCE
    max_per_material = max(1, Config.RAG_MAX_PER_MATERIAL)

    for hit in hits:
        distance = hit.get("distance")
        if max_distance >= 0 and (distance is None or distance > max_distance):
            continue
        material_id = hit["material_id"]
        if per_material.get(material_id, 0) >= max_per_material:
            continue
        selected.append(hit)
        per_material[material_id] = per_material.get(material_id, 0) + 1
        if len(selected) >= top_k:
            break
    return selected


def retrieve(question: str, course_id: int, student_id: int, top_k: int | None = None):
    """返回 (hits, visible_ids)。可见集合为空时绝不查向量库。"""
    top_k = Config.RAG_TOP_K if top_k is None else top_k
    material_ids = visible_material_ids(course_id, student_id)
    if not material_ids:
        return [], material_ids

    query_embedding = embed_query(question)
    # 过召回后再做距离与资料多样性过滤，避免过滤后只剩少量噪声片段。
    candidate_k = max(top_k * 4, 12)
    result = get_store().query(query_embedding, candidate_k, material_ids)

    vector_ids = result["ids"][0]
    distances = result["distances"][0]
    documents = result["documents"][0] if result.get("documents") else []
    metadatas = result["metadatas"][0] if result.get("metadatas") else []
    hits = _hydrate(vector_ids, distances, documents, metadatas, course_id, student_id)
    return _select_hits(hits, top_k), material_ids
