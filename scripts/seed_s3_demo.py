"""上传 S3 演示资料（可重复执行，已存在则跳过）。"""
import sys
from pathlib import Path

import pymysql
import requests

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from config import Config

BASE_URL = "http://127.0.0.1:5000"
PASSWORD = "123456"

DEMO = [
    ("t_wang", 1, "数据库系统原理课程教学大纲", "DB201_课程教学大纲.md", "text/markdown"),
    ("t_wang", 1, "数据库系统原理实验指导书", "DB201_实验指导书.docx",
     "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("t_wang", 1, "第 6 章 事务与并发控制课件", "DB201_第6章_事务与并发控制.pptx",
     "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    ("s_zhang", 1, "张一鸣的 BCNF 复习笔记", "学生笔记_BCNF复习.md", "text/markdown"),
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


def login(username):
    session = requests.Session()
    response = session.post(
        f"{BASE_URL}/login",
        data={"username": username, "password": PASSWORD},
        timeout=10,
    )
    response.raise_for_status()
    return session


def main():
    conn = connect()
    sessions = {name: login(name) for name in {item[0] for item in DEMO}}

    for username, course_id, title, filename, mime in DEMO:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, index_status, chunk_count FROM materials "
                "WHERE title=%s AND status='active'",
                (title,),
            )
            existing = cur.fetchone()
        if existing:
            print(f"跳过（已存在）：{title} [{existing['index_status']}, {existing['chunk_count']} 块]")
            continue

        path = BASE_DIR / "samples" / filename
        with open(path, "rb") as handle:
            response = sessions[username].post(
                f"{BASE_URL}/courses/{course_id}/materials/upload",
                data={"title": title},
                files={"file": (filename, handle, mime)},
                timeout=300,
            )
        if response.status_code != 200:
            print(f"失败：{title} http={response.status_code}")
            continue
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, visibility, index_status, chunk_count, index_error "
                "FROM materials WHERE title=%s AND status='active'",
                (title,),
            )
            row = cur.fetchone()
        print(f"上传：{title} -> {row}")

    conn.close()


if __name__ == "__main__":
    main()
