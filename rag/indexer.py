"""把一份资料变成可检索的向量：抽取 -> 切块 -> BGE -> SeekDB。"""
import pymysql

from config import Config

from .chunking import chunk_text
from .embedding import embed_texts
from .extract import extract_text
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


def index_material(material_id: int):
    """重建一份资料的索引，返回 (是否成功, 提示, 分块数)。"""
    conn = connect()
    store = None
    new_ids: list[str] = []

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM materials WHERE id = %s", (material_id,))
            material = cur.fetchone()
            if material is None:
                return False, "资料不存在", 0
            if material["status"] != "active":
                return False, "资料已删除，不能建立索引", 0

            cur.execute(
                "SELECT vector_id FROM doc_chunks WHERE material_id = %s",
                (material_id,),
            )
            old_ids = [row["vector_id"] for row in cur.fetchall()]

        store = get_store()
        store.delete_ids(old_ids)

        with conn.cursor() as cur:
            cur.execute("DELETE FROM doc_chunks WHERE material_id = %s", (material_id,))
            cur.execute(
                "UPDATE materials SET index_status = 'indexing', index_error = NULL WHERE id = %s",
                (material_id,),
            )

        path = Config.UPLOAD_DIR / material["stored_path"]
        text = extract_text(path)
        chunks = chunk_text(text, size=Config.CHUNK_SIZE, overlap=Config.CHUNK_OVERLAP)

        if not chunks:
            raise ValueError("没有切出任何文本块")
        if len(chunks) > Config.MAX_CHUNKS_PER_MATERIAL:
            raise ValueError(
                f"文档切出 {len(chunks)} 块，超过上限 {Config.MAX_CHUNKS_PER_MATERIAL}，请拆分后上传"
            )

        embeddings = embed_texts(chunks).tolist()
        new_ids = [f"m{material_id}_c{index:03d}" for index in range(len(chunks))]
        metadatas = [
            {
                "material_id": material_id,
                "course_id": material["course_id"],
                "owner_id": material["owner_id"],
                "visibility": material["visibility"],
                "chunk_no": index,
                "title": material["title"][:100],
            }
            for index in range(len(chunks))
        ]

        store.add_chunks(new_ids, chunks, metadatas, embeddings)

        conn.begin()
        try:
            with conn.cursor() as cur:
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
                cur.execute(
                    """
                    UPDATE materials
                    SET index_status = 'indexed', chunk_count = %s,
                        indexed_at = NOW(), index_error = NULL
                    WHERE id = %s
                    """,
                    (len(chunks), material_id),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

        return True, f"已切块 {len(chunks)} 段并写入 SeekDB", len(chunks)

    except Exception as exc:
        conn.rollback()
        if store is not None and new_ids:
            try:
                store.delete_ids(new_ids)
            except Exception:
                pass
        error_text = str(exc)[:250]
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE materials
                    SET index_status = 'failed', chunk_count = 0, index_error = %s
                    WHERE id = %s
                    """,
                    (error_text, material_id),
                )
        except Exception:
            pass
        return False, f"索引失败：{error_text}", 0

    finally:
        conn.close()
