#!/usr/bin/env python3
"""初始化 course_kb：建表 + 写入演示数据。

用法：
    .venv/bin/python scripts/init_db.py            # 建表（已存在则跳过），空库时写入种子数据
    .venv/bin/python scripts/init_db.py --reset    # 删表重建，并重新写入种子数据
"""
import argparse
import sys
from pathlib import Path

import pymysql
from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from config import Config  # noqa: E402

DROP_SQL = """
SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS qa_records;
DROP TABLE IF EXISTS doc_chunks;
DROP TABLE IF EXISTS materials;
DROP TABLE IF EXISTS enrollments;
DROP TABLE IF EXISTS course_teachers;
DROP TABLE IF EXISTS courses;
DROP TABLE IF EXISTS users;
SET FOREIGN_KEY_CHECKS = 1;
"""

SEED_USERS = [
    ("t_wang", "王建国", "teacher"),
    ("t_li", "李明", "teacher"),
    ("s_zhang", "张一鸣", "student"),
    ("s_liu", "刘思远", "student"),
    ("s_chen", "陈雨", "student"),
]

SEED_COURSES = [
    ("DB201", "数据库系统原理", 4.0, 60, "t_wang",
     "关系模型、SQL、事务、索引与查询优化。本课程资料将用于 RAG 问答演示。"),
    ("OS201", "操作系统", 4.0, 50, "t_li",
     "进程与线程、内存管理、文件系统与并发控制。"),
    ("DBF301", "数据库前沿专题", 1.0, 2, "t_wang",
     "容量只有 2 人，用于演示“课程已满”和并发选课的一致性控制。"),
]

SEED_ENROLLMENTS = [
    ("DB201", "s_zhang"),
    ("OS201", "s_liu"),
    ("DBF301", "s_liu"),
    ("DBF301", "s_chen"),
]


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


def split_statements(sql_text):
    statements = []
    for chunk in sql_text.split(";"):
        lines = [line for line in chunk.splitlines() if not line.strip().startswith("--")]
        stmt = "\n".join(lines).strip()
        if stmt:
            statements.append(stmt)
    return statements


def create_tables(conn):
    schema_path = BASE_DIR / "sql" / "schema.sql"
    sql_text = schema_path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        for stmt in split_statements(sql_text):
            cur.execute(stmt)
    print(f"建表完成：{schema_path}")


def reset_tables(conn):
    with conn.cursor() as cur:
        for stmt in split_statements(DROP_SQL):
            cur.execute(stmt)
    print("已删除全部旧表")


def seed(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM users")
        if cur.fetchone()["n"] > 0:
            print("用户表已有数据，跳过种子写入（需要重置请加 --reset）")
            return

        conn.begin()
        try:
            user_ids = {}
            for username, display_name, role in SEED_USERS:
                cur.execute(
                    """
                    INSERT INTO users (username, password_hash, display_name, role)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (username, generate_password_hash("123456"), display_name, role),
                )
                user_ids[username] = cur.lastrowid

            course_ids = {}
            for code, name, credit, capacity, teacher, description in SEED_COURSES:
                cur.execute(
                    """
                    INSERT INTO courses (code, name, credit, capacity, enrolled_count, description)
                    VALUES (%s, %s, %s, %s, 0, %s)
                    """,
                    (code, name, credit, capacity, description),
                )
                course_id = cur.lastrowid
                course_ids[code] = course_id
                cur.execute(
                    """
                    INSERT INTO course_teachers (course_id, teacher_id, is_owner)
                    VALUES (%s, %s, 1)
                    """,
                    (course_id, user_ids[teacher]),
                )

            for course_code, student in SEED_ENROLLMENTS:
                cur.execute(
                    """
                    INSERT INTO enrollments (course_id, student_id, status)
                    VALUES (%s, %s, 'enrolled')
                    """,
                    (course_ids[course_code], user_ids[student]),
                )

            cur.execute(
                """
                UPDATE courses
                SET enrolled_count = (
                    SELECT COUNT(*) FROM enrollments e
                    WHERE e.course_id = courses.id AND e.status = 'enrolled'
                )
                """
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    print("种子数据写入完成")


def print_summary(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM users) AS users,
              (SELECT COUNT(*) FROM courses) AS courses,
              (SELECT COUNT(*) FROM enrollments WHERE status = 'enrolled') AS enrollments,
              (SELECT COUNT(*) FROM materials) AS materials
            """
        )
        row = cur.fetchone()
    print("\n当前数据：")
    print(f"  用户 {row['users']} 人 / 课程 {row['courses']} 门 / "
          f"有效选课 {row['enrollments']} 条 / 资料 {row['materials']} 份")
    print("\n演示账号（密码均为 123456）：")
    print("  教师：t_wang（王建国）  t_li（李明）")
    print("  学生：s_zhang（张一鸣） s_liu（刘思远）  s_chen（陈雨）")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="删表重建并重新写入种子数据")
    args = parser.parse_args()

    conn = connect()
    try:
        if args.reset:
            reset_tables(conn)
        create_tables(conn)
        seed(conn)
        print_summary(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
