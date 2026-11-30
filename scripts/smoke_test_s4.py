#!/usr/bin/env python3
"""S4 课程 RAG 问答冒烟测试。

前提：Flask 在 127.0.0.1:5000 运行，数据库已初始化，S3 资料已索引。
用法：.venv/bin/python scripts/smoke_test_s4.py
"""
import json
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pymysql
import requests

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from config import Config  # noqa: E402
from rag.retriever import visible_material_ids  # noqa: E402

BASE_URL = "http://127.0.0.1:5000"
PASSWORD = "123456"
PREFIX = "S4测试-"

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


def ask(session, course_id, question):
    return session.post(
        f"{BASE_URL}/courses/{course_id}/qa",
        data={"question": question},
        timeout=300,
        allow_redirects=True,
    )


def upload(session, course_id, path: Path, title: str):
    with open(path, "rb") as handle:
        return session.post(
            f"{BASE_URL}/courses/{course_id}/materials/upload",
            data={"title": title},
            files={"file": (path.name, handle, "text/markdown")},
            timeout=300,
        )


def qid_of(response):
    values = parse_qs(urlparse(response.url).query).get("qid", [])
    return int(values[0]) if values else None


def cleanup(conn, teacher):
    """只清理由 S4 测试创建的数据，绝不清空其他软删除资料。"""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM qa_records WHERE question LIKE %s", (PREFIX + "%",))
    rows = q(
        conn,
        "SELECT id FROM materials WHERE title LIKE %s AND status='active'",
        (PREFIX + "%",),
    )
    for row in rows:
        teacher.post(f"{BASE_URL}/materials/{row['id']}/delete", timeout=10)

    # 路由删除采用软删除；物理清理仅限本测试前缀，便于重复运行且不污染演示库。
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
    student = login("s_zhang")
    outsider = login("s_liu")
    cleanup(conn, teacher)

    db201 = one(conn, "SELECT id FROM courses WHERE code='DB201'")["id"]
    student_id = one(conn, "SELECT id FROM users WHERE username='s_zhang'")["id"]
    outsider_id = one(conn, "SELECT id FROM users WHERE username='s_liu'")["id"]
    enrollment = one(
        conn,
        "SELECT status FROM enrollments WHERE course_id=%s AND student_id=%s",
        (db201, student_id),
    )
    if not enrollment or enrollment["status"] != "enrolled":
        raise RuntimeError("S4 测试前提不满足：请先用 s_zhang 选入 DB201，再运行测试。")

    # 1. 页面可访问
    page = student.get(f"{BASE_URL}/courses/{db201}/qa", timeout=10)
    check(
        "学生可访问课程问答页",
        page.status_code == 200 and "问课程资料" in page.text and "检索范围" in page.text,
        f"http={page.status_code}",
    )

    # 2. 提问并生成回答
    response = ask(student, db201, PREFIX + "结合老师的课件和我上传的笔记，解释 BCNF 与 3NF 的区别")
    qa_id = qid_of(response)
    check(
        "提问成功并跳转到回答页",
        response.status_code == 200 and qa_id is not None and "引用来源" in response.text,
        f"http={response.status_code}, qid={qa_id}",
    )
    check(
        "回答页显示实际生成模式",
        "检索摘要" in response.text or "DeepSeek ·" in response.text,
    )
    check(
        "回答包含 BCNF/3NF 内容",
        "BCNF" in response.text and "3NF" in response.text,
    )

    # 3. 引用结构：公共课件 + 私人笔记
    record = one(conn, "SELECT * FROM qa_records WHERE id=%s", (qa_id,))
    citations = json.loads(record["citations"]) if record and record["citations"] else []
    material_ids = {c["material_id"] for c in citations}
    check(
        "问答记录已写入数据库",
        record is not None
        and record["answer_mode"] in {"extractive", "llm"}
        and (record["answer_mode"] != "llm" or bool(record["model_name"]))
        and record["latency_ms"] is not None
        and len(citations) >= 2,
        str(record and {k: record[k] for k in ("answer_mode", "latency_ms")}),
    )
    check(
        "引用同时包含公共课件和私人笔记",
        any(mid in {row["id"] for row in q(
            conn,
            "SELECT id FROM materials WHERE course_id=%s AND status='active' AND visibility='public'",
            (db201,),
        )} for mid in material_ids)
        and any(mid in {row["id"] for row in q(
            conn,
            "SELECT id FROM materials WHERE course_id=%s AND status='active' AND visibility='private' AND owner_id=%s",
            (db201, student_id),
        )} for mid in material_ids),
        str(material_ids),
    )
    check(
        "引用都来自当前学生可见集合",
        all(mid in visible_material_ids(db201, student_id) for mid in material_ids),
        str(material_ids),
    )

    # 4. 可见集合与越权
    expected_visible = [
        row["id"]
        for row in q(
            conn,
            """
            SELECT m.id FROM materials m
            JOIN enrollments e
              ON e.course_id = m.course_id AND e.student_id = %s AND e.status = 'enrolled'
            WHERE m.course_id = %s AND m.status = 'active' AND m.index_status = 'indexed'
              AND (m.owner_id = %s OR m.visibility = 'public')
            ORDER BY m.id
            """,
            (student_id, db201, student_id),
        )
    ]
    actual_visible = visible_material_ids(db201, student_id)
    check(
        "已选课学生可见集合与 SQL 白名单一致",
        actual_visible == expected_visible and len(actual_visible) >= 1,
        str(actual_visible),
    )
    check("未选课学生可见集合为空", visible_material_ids(db201, outsider_id) == [])

    response = ask(outsider, db201, PREFIX + "越权提问")
    check("未选课学生提问被 403 拦截", response.status_code == 403, f"http={response.status_code}")

    response = teacher.get(f"{BASE_URL}/courses/{db201}/qa", timeout=10)
    check("教师访问学生问答页被 403", response.status_code == 403, f"http={response.status_code}")

    # 5. 临时资料：上传 -> 可引用 -> 删除 -> 不可引用
    temp = Path(tempfile.gettempdir()) / "s4_row_lock.md"
    temp.write_text(
        "# 选课行锁测试资料\n\n"
        "选课事务必须使用 SELECT capacity, enrolled_count FROM courses WHERE id = %s FOR UPDATE。\n"
        "FOR UPDATE 会锁住课程行，让并发选课的容量判断串行化，避免两个学生同时抢到最后一个名额。\n"
        "更新 enrolled_count 后提交事务，第二个事务看到已满就会返回容量不足。\n",
        encoding="utf-8",
    )
    upload_response = upload(teacher, db201, temp, PREFIX + "行锁资料")
    temp_row = one(
        conn,
        "SELECT * FROM materials WHERE title=%s AND status='active'",
        (PREFIX + "行锁资料",),
    )
    check(
        "临时公共资料上传并索引成功",
        upload_response.status_code == 200 and temp_row is not None and temp_row["index_status"] == "indexed",
        str(temp_row),
    )

    response = ask(student, db201, PREFIX + "选课为什么需要使用 SELECT FOR UPDATE 行锁？")
    temp_citations = json.loads(
        one(conn, "SELECT citations FROM qa_records WHERE id=%s", (qid_of(response),))["citations"]
    )
    check(
        "新资料能被检索并进入引用",
        temp_row is not None and temp_row["id"] in {c["material_id"] for c in temp_citations},
        str([c["material_id"] for c in temp_citations]),
    )

    teacher.post(f"{BASE_URL}/materials/{temp_row['id']}/delete", timeout=10)
    chunk_count = one(
        conn,
        "SELECT COUNT(*) AS n FROM doc_chunks WHERE material_id=%s",
        (temp_row["id"],),
    )["n"]
    check("删除临时资料后分块清零", chunk_count == 0, f"chunks={chunk_count}")

    response = ask(student, db201, PREFIX + "删除资料后还能引用行锁资料吗？")
    after_citations = json.loads(
        one(conn, "SELECT citations FROM qa_records WHERE id=%s", (qid_of(response),))["citations"]
    )
    check(
        "删除后不再引用该资料的 material_id",
        temp_row["id"] not in {c["material_id"] for c in after_citations},
        str([c["material_id"] for c in after_citations]),
    )

    # 5.1 完全无关的问题应拒答，而不是硬凑 Top-K 引用
    response = ask(student, db201, PREFIX + "番茄炒蛋怎么做？")
    unrelated_id = qid_of(response)
    unrelated = one(conn, "SELECT * FROM qa_records WHERE id=%s", (unrelated_id,))
    unrelated_citations = json.loads(unrelated["citations"]) if unrelated else None
    check(
        "无关问题触发资料不足拒答",
        unrelated is not None
        and "足够相关" in unrelated["answer"]
        and unrelated_citations == [],
        str(unrelated and unrelated["answer"]),
    )

    # 6. 退课后问答权限立即失效，重新选课恢复
    student.post(f"{BASE_URL}/courses/{db201}/drop", timeout=10)
    try:
        check("退课后可见集合为空", visible_material_ids(db201, student_id) == [])
        response = student.get(f"{BASE_URL}/courses/{db201}/qa", timeout=10)
        check("退课后问答页 403", response.status_code == 403, f"http={response.status_code}")
    finally:
        # 即使中途请求或断言失败，也先恢复演示账号的选课状态。
        student.post(f"{BASE_URL}/courses/{db201}/enroll", timeout=10)

    check("重新选课后可见集合恢复", visible_material_ids(db201, student_id) == expected_visible)
    response = student.get(f"{BASE_URL}/courses/{db201}/qa", timeout=10)
    check("重新选课后问答页恢复 200", response.status_code == 200, f"http={response.status_code}")

    # 7. 清理：只处理 S4 测试前缀数据
    cleanup(conn, teacher)
    temp.unlink(missing_ok=True)
    leftover = one(conn, "SELECT COUNT(*) AS n FROM qa_records WHERE question LIKE %s", (PREFIX + "%",))["n"]
    check("测试问答记录已清理", leftover == 0, f"leftover={leftover}")

    conn.close()
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    if passed != len(results):
        sys.exit(1)


if __name__ == "__main__":
    main()
