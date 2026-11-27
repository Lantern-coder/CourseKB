#!/usr/bin/env python3
"""CourseKB 冒烟测试：登录、权限、选课/退课、容量已满、并发选课、统计。

前提：Flask 已在 127.0.0.1:5000 运行，数据库已初始化。
用法：.venv/bin/python scripts/smoke_test.py
"""
import http.cookiejar
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pymysql

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from config import Config  # noqa: E402

BASE_URL = "http://127.0.0.1:5000"
PASSWORD = "123456"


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


def course_id(conn, code):
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM courses WHERE code = %s", (code,))
        row = cur.fetchone()
    return row["id"] if row else None


def new_session():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def request(opener, path, data=None):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(BASE_URL + path, data=body)
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.getcode(), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def login(username, password=PASSWORD):
    opener = new_session()
    code, body = request(opener, "/login", {"username": username, "password": password})
    return opener, code, body


results = []


def check(name, condition, detail=""):
    results.append((name, bool(condition), detail))
    print(f"{'PASS' if condition else 'FAIL'}: {name}" + (f" —— {detail}" if detail and not condition else ""))


def main():
    conn = db()
    db201 = course_id(conn, "DB201")
    os201 = course_id(conn, "OS201")
    dbf301 = course_id(conn, "DBF301")

    # 1. 登录页
    code, body = request(new_session(), "/login")
    check("登录页可访问", code == 200 and "把课程资料" in body, f"http={code}")

    # 2. 错误密码
    _, code, body = login("t_wang", "wrong")
    check("错误密码返回 401", code == 401 and "用户名或密码错误" in body, f"http={code}")

    # 3. 教师登录
    teacher, code, body = login("t_wang")
    check("教师登录成功", code == 200 and "新建课程" in body and "DB201" in body, f"http={code}")
    check("教师只看到自己的课", "OS201" not in body, "教师列表不应出现李明老师的 OS201")

    # 4. 搜索
    code, body = request(teacher, "/courses?q=DB201")
    check("按课程号搜索", code == 200 and "DB201" in body and "DBF301" not in body, f"http={code}")

    # 5. 学生登录与已选状态
    student, code, body = login("s_zhang")
    check("学生登录成功", code == 200 and "已选" in body, f"http={code}")

    # 6. 重复选课
    code, body = request(student, f"/courses/{db201}/enroll", {})
    check("重复选课被拦截", "不能重复选课" in body, f"http={code}")

    # 7. 容量已满
    code, body = request(student, f"/courses/{dbf301}/enroll", {})
    check("容量已满被拦截", "课程容量已满" in body, f"http={code}")

    # 8. 未选课退课
    code, body = request(student, f"/courses/{os201}/drop", {})
    check("未选课不能退课", "尚未选中这门课" in body, f"http={code}")

    # 9. 退课 -> 再选
    _, body = request(student, f"/courses/{db201}/drop", {})
    check("退课成功", "退课成功" in body)
    _, body = request(student, f"/courses/{db201}/enroll", {})
    check("退课后可以重新选课", "选课成功" in body)

    # 10. 统计页
    code, body = request(teacher, "/stats")
    check("统计页可访问", code == 200 and "数据统计" in body and "一致" in body, f"http={code}")

    # 11. 角色越权
    code, body = request(teacher, f"/courses/{db201}/enroll", {})
    check("教师不能执行选课", code == 403 and "没有权限" in body, f"http={code}")
    code, body = request(student, "/courses/create")
    check("学生不能进入建课页", code == 403 and "没有权限" in body, f"http={code}")

    # 12. 404
    code, body = request(student, "/courses/99999")
    check("不存在的课程返回 404", code == 404 and "页面不存在" in body, f"http={code}")

    # 13. 教师建课 + 课程号唯一
    code, body = request(
        teacher,
        "/courses/create",
        {"code": "TST901", "name": "冒烟测试课程", "credit": "2", "capacity": "10", "description": "自动化测试"},
    )
    check("教师建课成功", code == 200 and "冒烟测试课程" in body, f"http={code}")
    code, body = request(
        teacher,
        "/courses/create",
        {"code": "TST901", "name": "重复课程号", "credit": "2", "capacity": "10", "description": ""},
    )
    check("课程号唯一性拦截", code == 400 and "已存在" in body, f"http={code}")

    # 14. 并发抢最后一个名额
    request(
        teacher,
        "/courses/create",
        {"code": "CONC01", "name": "并发测试班", "credit": "1", "capacity": "1", "description": "容量 1"},
    )
    conc_id = course_id(conn, "CONC01")
    liu, _, _ = login("s_liu")
    chen, _, _ = login("s_chen")
    barrier = threading.Barrier(2)
    outputs = {}

    def race(name, opener):
        barrier.wait()
        outputs[name] = request(opener, f"/courses/{conc_id}/enroll", {})

    threads = [
        threading.Thread(target=race, args=("liu", liu)),
        threading.Thread(target=race, args=("chen", chen)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    bodies = [v[1] for v in outputs.values()]
    success = sum(1 for b in bodies if "选课成功，课程已加入你的课表" in b)
    full = sum(1 for b in bodies if "课程容量已满，暂时无法选课" in b)
    check("并发选课只有一人成功", success == 1 and full == 1, f"success={success}, full={full}")

    with conn.cursor() as cur:
        cur.execute(
            "SELECT enrolled_count, (SELECT COUNT(*) FROM enrollments e WHERE e.course_id=%s AND e.status='enrolled') AS actual "
            "FROM courses WHERE id=%s",
            (conc_id, conc_id),
        )
        row = cur.fetchone()
    check("并发后计数一致且不超卖", row["enrolled_count"] == 1 and row["actual"] == 1, str(row))

    # 清理测试课程
    with conn.cursor() as cur:
        cur.execute("DELETE FROM courses WHERE code IN ('TST901', 'CONC01')")
    conn.close()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果：{passed}/{len(results)} 项通过")
    if passed != len(results):
        sys.exit(1)


if __name__ == "__main__":
    main()
