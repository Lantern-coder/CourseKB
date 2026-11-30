"""把一份资料变成可检索的向量：抽取 -> 切块 -> BGE -> SeekDB。

重建采用“新向量先行、MySQL 映射最后切换”的方式。旧分块和旧向量在新索引
成功前始终保留；SeekDB 中没有 MySQL 分块映射的临时记录不会进入 RAG 上下文。
"""
import logging
import uuid

import pymysql

from config import Config

from .chunking import chunk_text
from .embedding import embed_texts
from .extract import extract_text
from .vector_store import get_store

logger = logging.getLogger(__name__)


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


def _metadata(material, title, chunk_no):
    return {
        "material_id": material["id"],
        "course_id": material["course_id"],
        "owner_id": material["owner_id"],
        "visibility": material["visibility"],
        "chunk_no": chunk_no,
        "title": title[:100],
    }


def sync_material_metadata(material_id: int):
    """把标题等可编辑字段同步到已有 SeekDB 记录，返回同步数量。"""
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM materials WHERE id = %s", (material_id,))
            material = cur.fetchone()
            if material is None or material["status"] != "active":
                return 0
            cur.execute(
                "SELECT vector_id, chunk_no FROM doc_chunks WHERE material_id = %s ORDER BY chunk_no",
                (material_id,),
            )
            rows = cur.fetchall()
        if not rows:
            return 0
        get_store().update_metadatas(
            [row["vector_id"] for row in rows],
            [_metadata(material, material["title"], row["chunk_no"]) for row in rows],
        )
        return len(rows)
    finally:
        conn.close()


def index_material(material_id: int, replacement: dict | None = None):
    """建立或重建索引，返回 (是否成功, 提示, 当前可用分块数)。

    replacement 可携带 title/original_name/stored_path/mime_type/size_bytes。
    传入时只有索引成功才会在同一 MySQL 事务中切换文件元数据。
    """
    conn = connect()
    store = None
    new_ids: list[str] = []
    replaced_ids: list[str] = []

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM materials WHERE id = %s", (material_id,))
            material = cur.fetchone()
            if material is None:
                return False, "资料不存在", 0
            if material["status"] != "active":
                return False, "资料已删除，不能建立索引", 0

        replacement = replacement or {}
        title = replacement.get("title", material["title"])
        stored_path = replacement.get("stored_path", material["stored_path"])
        path = Config.UPLOAD_DIR / stored_path

        # 这些耗时步骤发生在任何旧数据删除之前。
        text = extract_text(path)
        chunks = chunk_text(text, size=Config.CHUNK_SIZE, overlap=Config.CHUNK_OVERLAP)
        if not chunks:
            raise ValueError("没有切出任何文本块")
        if len(chunks) > Config.MAX_CHUNKS_PER_MATERIAL:
            raise ValueError(
                f"文档切出 {len(chunks)} 块，超过上限 {Config.MAX_CHUNKS_PER_MATERIAL}，请拆分后上传"
            )

        embeddings = embed_texts(chunks).tolist()
        run_id = uuid.uuid4().hex[:16]
        new_ids = [f"m{material_id}_r{run_id}_c{index:04d}" for index in range(len(chunks))]
        metadatas = [_metadata(material, title, index) for index in range(len(chunks))]

        # 临时新向量尚没有 MySQL doc_chunks 映射，因此不会越过 _hydrate 进入回答。
        store = get_store()
        store.add_chunks(new_ids, chunks, metadatas, embeddings)

        conn.begin()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM materials WHERE id = %s FOR UPDATE", (material_id,))
                current = cur.fetchone()
                if current is None or current["status"] != "active":
                    raise ValueError("资料在索引期间已删除，本次结果未生效")

                cur.execute(
                    "SELECT vector_id FROM doc_chunks WHERE material_id = %s FOR UPDATE",
                    (material_id,),
                )
                replaced_ids = [row["vector_id"] for row in cur.fetchall()]
                cur.execute("DELETE FROM doc_chunks WHERE material_id = %s", (material_id,))
                cur.executemany(
                    """
                    INSERT INTO doc_chunks (material_id, chunk_no, content, vector_id)
                    VALUES (%s, %s, %s, %s)
                    """,
                    [
                        (material_id, index, chunk, new_ids[index])
                        for index, chunk in enumerate(chunks)
                    ],
                )

                index_values = (
                    len(chunks),
                    material_id,
                )
                if replacement:
                    cur.execute(
                        """
                        UPDATE materials
                        SET title = %s, original_name = %s, stored_path = %s,
                            mime_type = %s, size_bytes = %s,
                            index_status = 'indexed', chunk_count = %s,
                            indexed_at = NOW(), index_error = NULL
                        WHERE id = %s
                        """,
                        (
                            title,
                            replacement["original_name"],
                            replacement["stored_path"],
                            replacement["mime_type"],
                            replacement["size_bytes"],
                            len(chunks),
                            material_id,
                        ),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE materials
                        SET index_status = 'indexed', chunk_count = %s,
                            indexed_at = NOW(), index_error = NULL
                        WHERE id = %s
                        """,
                        index_values,
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

        # 映射已经切换；旧向量即使删除失败也会因缺少 MySQL 映射而被过滤。
        if replaced_ids:
            try:
                store.delete_ids(replaced_ids)
            except Exception:
                logger.exception("旧向量清理失败，MySQL 映射已切换，不影响检索权限")

        return True, f"已切块 {len(chunks)} 段并写入 SeekDB", len(chunks)

    except Exception as exc:
        conn.rollback()
        if store is not None and new_ids:
            try:
                store.delete_ids(new_ids)
            except Exception:
                logger.exception("临时向量清理失败；这些记录没有 MySQL 映射，不会进入检索")

        error_text = str(exc)[:250]
        current_count = 0
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM doc_chunks WHERE material_id = %s",
                    (material_id,),
                )
                current_count = cur.fetchone()["n"]
                if current_count:
                    cur.execute(
                        """
                        UPDATE materials
                        SET index_status = 'indexed', chunk_count = %s, index_error = %s
                        WHERE id = %s
                        """,
                        (current_count, f"本次重建失败，已保留旧索引：{error_text}"[:255], material_id),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE materials
                        SET index_status = 'failed', chunk_count = 0, index_error = %s
                        WHERE id = %s
                        """,
                        (error_text, material_id),
                    )
        except Exception:
            logger.exception("索引失败状态回写失败")

        preserved = "；已保留原有可用索引" if current_count else ""
        return False, f"索引失败：{error_text}{preserved}", current_count

    finally:
        conn.close()
