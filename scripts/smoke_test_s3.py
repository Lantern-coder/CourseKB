#!/usr/bin/env python3
"""S3 资料管理与索引冒烟测试。

前提：Flask 在 127.0.0.1:5000 运行，数据库已初始化。
用法：.venv/bin/python scripts/smoke_test_s3.py
"""
import sys
import tempfile
from pathlib import Path

import pymysql
import requests
from pypdf import PdfWriter

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from config import Config  # noqa: E402
from rag.vector_store import get_store  # noqa: E402

BASE_URL = "http://127.0.0.1:5000"
PASSWORD = "123456"
PREFIX = "S3测试-"

results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'}: {name}" + (f" —— {detail}" if detail and not condition else ""))


def db():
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


def q(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()


def one(conn, sql, params=None):
    rows = q(conn, sql, params)
    return rows[0] if rows else None


def login(username):
    session = requests.Session()
    response = session.post(
        f"{BASE_URL}/login",
        data={"username": username, "password": PASSWORD},
        timeout=10,
    )
    assert response.status_code == 200, f"登录 {username} 失败：{response.status_code}"
    return session


def upload(session, course_id, path: Path, title: str, content_type="application/octet-stream"):
    with open(path, "rb") as handle:
        return session.post(
            f"{BASE_URL}/courses/{course_id}/materials/upload",
            data={"title": title},
            files={"file": (path.name, handle, content_type)},
            timeout=300,
        )


def cleanup_prefix(conn, teacher, student):
    rows = q(
        conn,
        "SELECT m.id, m.owner_id, u.username FROM materials m JOIN users u ON u.id=m.owner_id "
        "WHERE m.title LIKE %s AND m.status='active'",
        (PREFIX + "%",),
    )
    for row in rows:
        session = teacher if row["username"] == "t_wang" else student
        session.post(f"{BASE_URL}/materials/{row['id']}/delete", timeout=10)

    # 软删除由业务路由完成；物理清理只限本测试前缀，避免重复运行积累测试行。
    with conn.cursor() as cur:
        cur.execute(
            """
            DELETE dc FROM doc_chunks dc
            JOIN materials m ON m.id = dc.material_id
            WHERE m.title LIKE %s
            """,
            (PREFIX + "%",),
        )
        cur.execute("DELETE FROM materials WHERE title LIKE %s", (PREFIX + "%",))


def main():
    conn = db()
    teacher = login("t_wang")
    other_teacher = login("t_li")
    student = login("s_zhang")
    outsider = login("s_liu")
    cleanup_prefix(conn, teacher, student)

    db201 = one(conn, "SELECT id FROM courses WHERE code='DB201'")["id"]
    start_vector_count = get_store().count()

    # 1. 非授课教师不能上传
    response = upload(other_teacher, db201, BASE_DIR / "samples" / "DB201_课程教学大纲.md", PREFIX + "越权")
    check("非授课教师上传被 403 拦截", response.status_code == 403, f"http={response.status_code}")

    # 2. 未选课学生不能上传
    response = upload(outsider, db201, BASE_DIR / "samples" / "学生笔记_BCNF复习.md", PREFIX + "越权笔记")
    check("未选课学生上传被 403 拦截", response.status_code == 403, f"http={response.status_code}")

    # 3. 非法扩展名
    bad_file = Path(tempfile.gettempdir()) / "bad.exe"
    bad_file.write_bytes(b"MZ fake executable")
    before = one(conn, "SELECT COUNT(*) AS n FROM materials")["n"]
    response = upload(teacher, db201, bad_file, PREFIX + "非法文件", "application/octet-stream")
    after = one(conn, "SELECT COUNT(*) AS n FROM materials")["n"]
    check(
        "非法扩展名被拒绝且不落库",
        response.status_code == 200 and "不支持的文件类型" in response.text and before == after,
        f"http={response.status_code}, before={before}, after={after}",
    )

    # 4. 教师上传公共资料并自动索引
    response = upload(
        teacher,
        db201,
        BASE_DIR / "samples" / "DB201_课程教学大纲.md",
        PREFIX + "教学大纲",
        "text/markdown",
    )
    material = one(
        conn,
        "SELECT * FROM materials WHERE title=%s AND status='active'",
        (PREFIX + "教学大纲",),
    )
    chunks = one(
        conn,
        "SELECT COUNT(*) AS n FROM doc_chunks WHERE material_id=%s",
        (material["id"],),
    )["n"] if material else 0
    check(
        "教师上传公共资料成功",
        response.status_code == 200 and material is not None and "上传成功" in response.text,
        f"http={response.status_code}",
    )
    check(
        "公共资料已切块并写入 SeekDB",
        material is not None
        and material["index_status"] == "indexed"
        and material["chunk_count"] > 0
        and chunks == material["chunk_count"],
        str(material),
    )
    syllabus_id = material["id"] if material else None

    # 5. 已选课学生能看到公共资料，未选课学生看不到
    page = student.get(f"{BASE_URL}/courses/{db201}", timeout=10).text
    outsider_page = outsider.get(f"{BASE_URL}/courses/{db201}", timeout=10).text
    check("已选课学生能看到公共资料", PREFIX + "教学大纲" in page)
    check(
        "未选课学生看不到资料区",
        PREFIX + "教学大纲" not in outsider_page and "资料区暂不可访问" in outsider_page,
    )

    # 5.1 按标题/类型筛选
    filtered = teacher.get(f"{BASE_URL}/courses/{db201}?mq=教学大纲", timeout=10).text
    check(
        "按资料标题筛选",
        PREFIX + "教学大纲" in filtered and "第 6 章 事务与并发控制课件" not in filtered,
    )
    filtered = teacher.get(f"{BASE_URL}/courses/{db201}?mtype=pptx", timeout=10).text
    check(
        "按资料类型筛选",
        "第 6 章 事务与并发控制课件" in filtered and PREFIX + "教学大纲" not in filtered,
    )

    # 6. 未选课学生直接下载被 403
    response = outsider.get(f"{BASE_URL}/materials/{syllabus_id}/download", timeout=10, allow_redirects=False)
    check("未选课学生下载公共资料被 403", response.status_code == 403, f"http={response.status_code}")

    # 7. 学生上传私人笔记
    response = upload(
        student,
        db201,
        BASE_DIR / "samples" / "学生笔记_BCNF复习.md",
        PREFIX + "私人笔记",
        "text/markdown",
    )
    note = one(
        conn,
        "SELECT * FROM materials WHERE title=%s AND status='active'",
        (PREFIX + "私人笔记",),
    )
    check(
        "学生上传私人笔记成功",
        response.status_code == 200 and note is not None and "上传成功" in response.text,
        f"http={response.status_code}",
    )
    check("私人笔记 visibility=private", note is not None and note["visibility"] == "private", str(note))

    # 8. 教师看不到学生的私人笔记
    teacher_page = teacher.get(f"{BASE_URL}/courses/{db201}", timeout=10).text
    check("教师看不到学生私人笔记", PREFIX + "私人笔记" not in teacher_page)

    # 9. 教师不能下载/修改学生的私人笔记
    response = teacher.get(f"{BASE_URL}/materials/{note['id']}/download", timeout=10, allow_redirects=False)
    check("教师下载私人笔记被 403", response.status_code == 403, f"http={response.status_code}")
    response = teacher.get(f"{BASE_URL}/materials/{note['id']}/edit", timeout=10, allow_redirects=False)
    check("教师编辑私人笔记被 403", response.status_code == 403, f"http={response.status_code}")

    # 10. 学生修改自己的笔记标题
    response = student.post(
        f"{BASE_URL}/materials/{note['id']}/edit",
        data={"title": PREFIX + "私人笔记-已改名"},
        timeout=10,
    )
    renamed = one(conn, "SELECT title FROM materials WHERE id=%s", (note["id"],))
    check(
        "学生修改私人笔记标题成功",
        response.status_code == 200 and renamed["title"] == PREFIX + "私人笔记-已改名",
        str(renamed),
    )

    # 10.1 用无文本 PDF 替换：旧文件、标题和旧索引必须保留
    old_path = Config.UPLOAD_DIR / note["stored_path"]
    old_vectors = [row["vector_id"] for row in q(
        conn, "SELECT vector_id FROM doc_chunks WHERE material_id=%s ORDER BY chunk_no", (note["id"],)
    )]
    rejected_pdf = Path(tempfile.gettempdir()) / "rejected_replacement.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(rejected_pdf, "wb") as handle:
        writer.write(handle)
    with open(rejected_pdf, "rb") as handle:
        response = student.post(
            f"{BASE_URL}/materials/{note['id']}/edit",
            data={"title": PREFIX + "不应生效的新标题"},
            files={"file": ("空白替换.pdf", handle, "application/pdf")},
            timeout=300,
        )
    rejected = one(conn, "SELECT * FROM materials WHERE id=%s", (note["id"],))
    current_vectors = [row["vector_id"] for row in q(
        conn, "SELECT vector_id FROM doc_chunks WHERE material_id=%s ORDER BY chunk_no", (note["id"],)
    )]
    check(
        "失败替换不覆盖旧文件与资料元数据",
        response.status_code == 200
        and rejected["title"] == PREFIX + "私人笔记-已改名"
        and rejected["stored_path"] == note["stored_path"]
        and rejected["index_status"] == "indexed"
        and rejected["chunk_count"] == len(old_vectors)
        and old_path.exists()
        and "本次替换未生效" in response.text,
        str(rejected),
    )
    check("失败替换保留旧向量映射", current_vectors == old_vectors and len(old_vectors) > 0)
    rejected_pdf.unlink(missing_ok=True)

    # 11. 学生替换自己的笔记文件并重建索引
    with open(BASE_DIR / "samples" / "学生笔记_BCNF复习.md", "rb") as handle:
        response = student.post(
            f"{BASE_URL}/materials/{note['id']}/edit",
            data={"title": PREFIX + "私人笔记-已改名"},
            files={"file": ("新笔记.md", handle, "text/markdown")},
            timeout=300,
        )
    updated = one(conn, "SELECT * FROM materials WHERE id=%s", (note["id"],))
    check(
        "替换文件后重建索引成功",
        response.status_code == 200
        and updated["index_status"] == "indexed"
        and updated["chunk_count"] > 0
        and "资料已更新" in response.text,
        str(updated),
    )
    check("替换后旧文件已清理", not old_path.exists(), str(old_path))

    # 12. 教师修改公共资料标题
    response = teacher.post(
        f"{BASE_URL}/materials/{syllabus_id}/edit",
        data={"title": PREFIX + "教学大纲-已改名"},
        timeout=10,
    )
    changed = one(conn, "SELECT title FROM materials WHERE id=%s", (syllabus_id,))
    check(
        "教师修改公共资料标题成功",
        response.status_code == 200 and changed["title"] == PREFIX + "教学大纲-已改名",
        str(changed),
    )
    vector_row = one(conn, "SELECT vector_id FROM doc_chunks WHERE material_id=%s LIMIT 1", (syllabus_id,))
    metadata = get_store().collection.get(ids=[vector_row["vector_id"]], include=["metadatas"])["metadatas"][0]
    check("资料标题同步到 SeekDB 元数据", metadata.get("title") == changed["title"], str(metadata))

    # 13. 删除公共资料，分块同步清空
    response = teacher.post(f"{BASE_URL}/materials/{syllabus_id}/delete", timeout=10)
    deleted = one(
        conn,
        "SELECT status, chunk_count FROM materials WHERE id=%s",
        (syllabus_id,),
    )
    chunk_rows = one(
        conn,
        "SELECT COUNT(*) AS n FROM doc_chunks WHERE material_id=%s",
        (syllabus_id,),
    )["n"]
    check(
        "教师删除公共资料成功",
        response.status_code == 200 and deleted["status"] == "deleted" and chunk_rows == 0,
        f"material={deleted}, chunks={chunk_rows}",
    )
    check(
        "删除后课程页不再显示该资料",
        PREFIX + "教学大纲" not in teacher.get(f"{BASE_URL}/courses/{db201}", timeout=10).text,
    )

    # 13.1 退课后，即使知道私人笔记 URL 也不能继续操作
    try:
        student.post(f"{BASE_URL}/courses/{db201}/drop", timeout=10)
        dropped = one(
            conn,
            "SELECT status FROM enrollments WHERE course_id=%s AND student_id=%s",
            (db201, note["owner_id"]),
        )
        check("私人笔记测试前退课成功", dropped and dropped["status"] == "dropped", str(dropped))

        for label, method, path in (
            ("下载", "get", f"/materials/{note['id']}/download"),
            ("编辑", "get", f"/materials/{note['id']}/edit"),
            ("重建索引", "post", f"/materials/{note['id']}/reindex"),
            ("删除", "post", f"/materials/{note['id']}/delete"),
        ):
            response = getattr(student, method)(
                f"{BASE_URL}{path}", timeout=10, allow_redirects=False
            )
            check(
                f"退课后直接{label}私人笔记被 403",
                response.status_code == 403,
                f"http={response.status_code}",
            )
    finally:
        # 无论断言或请求是否失败，都恢复演示账号的选课状态。
        student.post(f"{BASE_URL}/courses/{db201}/enroll", timeout=10)

    response = student.get(
        f"{BASE_URL}/materials/{note['id']}/download", timeout=10, allow_redirects=False
    )
    check("重新选课后私人笔记下载恢复", response.status_code == 200, f"http={response.status_code}")

    # 14. 删除私人笔记
    response = student.post(f"{BASE_URL}/materials/{note['id']}/delete", timeout=10)
    deleted_note = one(conn, "SELECT status FROM materials WHERE id=%s", (note["id"],))
    check(
        "学生删除私人笔记成功",
        response.status_code == 200 and deleted_note["status"] == "deleted",
        str(deleted_note),
    )

    # 15. 无文本 PDF：文件保存但索引失败，可重试
    blank_pdf = Path(tempfile.gettempdir()) / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(blank_pdf, "wb") as handle:
        writer.write(handle)
    response = upload(teacher, db201, blank_pdf, PREFIX + "空白PDF", "application/pdf")
    blank = one(
        conn,
        "SELECT * FROM materials WHERE title=%s AND status='active'",
        (PREFIX + "空白PDF",),
    )
    check(
        "无文本 PDF 保存成功但索引失败",
        response.status_code == 200
        and blank is not None
        and blank["index_status"] == "failed"
        and "自动索引失败" in response.text,
        str(blank),
    )
    check(
        "失败状态在资料列表显示",
        "失败" in teacher.get(f"{BASE_URL}/courses/{db201}", timeout=10).text,
    )
    response = teacher.post(f"{BASE_URL}/materials/{blank['id']}/reindex", timeout=300)
    still_failed = one(conn, "SELECT index_status FROM materials WHERE id=%s", (blank["id"],))
    check(
        "重建索引仍失败并给出提示",
        response.status_code == 200 and still_failed["index_status"] == "failed" and "索引失败" in response.text,
        str(still_failed),
    )
    teacher.post(f"{BASE_URL}/materials/{blank['id']}/delete", timeout=10)

    # 16. 空文件被拒绝
    empty = Path(tempfile.gettempdir()) / "empty.txt"
    empty.write_bytes(b"")
    response = upload(teacher, db201, empty, PREFIX + "空文件", "text/plain")
    check(
        "空文件被拒绝",
        response.status_code == 200 and "上传的文件为空" in response.text,
    )

    # 16.1 超过上限被 413 拦截
    large = Path(tempfile.gettempdir()) / "large.txt"
    with open(large, "wb") as handle:
        handle.write(b"x" * ((Config.MAX_UPLOAD_MB + 1) * 1024 * 1024))
    response = upload(teacher, db201, large, PREFIX + "超大文件", "text/plain")
    check(
        f"超过 {Config.MAX_UPLOAD_MB}MB 被 413 拦截",
        response.status_code == 413 and f"{Config.MAX_UPLOAD_MB}MB" in response.text,
        f"http={response.status_code}",
    )
    large.unlink(missing_ok=True)

    # 17. 最终一致性：没有遗留任何测试资料行
    cleanup_prefix(conn, teacher, student)
    leftover = one(
        conn,
        "SELECT COUNT(*) AS n FROM materials WHERE title LIKE %s",
        (PREFIX + "%",),
    )["n"]
    check("测试资料已全部清理", leftover == 0, f"leftover={leftover}")

    end_vector_count = get_store().count()
    check(
        "向量数量回到测试前水平",
        end_vector_count == start_vector_count,
        f"start={start_vector_count}, end={end_vector_count}",
    )

    for path in (bad_file, blank_pdf, empty, large):
        path.unlink(missing_ok=True)
    conn.close()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    if passed != len(results):
        sys.exit(1)


if __name__ == "__main__":
    main()
