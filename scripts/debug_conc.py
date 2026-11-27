import http.cookiejar
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

BASE_URL = "http://127.0.0.1:5000"


def new_session():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def request(opener, path, data=None):
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(BASE_URL + path, data=body)
    with opener.open(req, timeout=30) as resp:
        return resp.getcode(), resp.read().decode("utf-8"), resp.geturl()


def login(username):
    opener = new_session()
    request(opener, "/login", {"username": username, "password": "123456"})
    return opener


teacher = login("t_wang")
request(teacher, "/courses/create", {"code": "DBG02", "name": "并发调试班", "credit": "1", "capacity": "1", "description": ""})

import pymysql
from config import Config

conn = pymysql.connect(host=Config.DB_HOST, port=Config.DB_PORT, user=Config.DB_USER, password=Config.DB_PASSWORD, database=Config.DB_NAME, autocommit=True)
with conn.cursor() as cur:
    cur.execute("SELECT id FROM courses WHERE code='DBG02'")
    course_id = cur.fetchone()[0]
print("course_id", course_id)

liu = login("s_liu")
chen = login("s_chen")
barrier = threading.Barrier(2)
outputs = {}


def race(name, opener):
    barrier.wait()
    code, body, url = request(opener, f"/courses/{course_id}/enroll", {})
    outputs[name] = (code, body, url)


threads = [threading.Thread(target=race, args=("liu", liu)), threading.Thread(target=race, args=("chen", chen))]
for t in threads:
    t.start()
for t in threads:
    t.join()

for name, (code, body, url) in outputs.items():
    print("=" * 20, name, code, url)
    for phrase in ["选课成功", "课程容量已满", "不能重复选课", "你已经选过"]:
        if phrase in body:
            index = body.find(phrase)
            print("FOUND", phrase, "->", body[max(0, index - 80):index + 60].replace("\n", " "))
    print("body length", len(body))

# cleanup
with conn.cursor() as cur:
    cur.execute("DELETE FROM courses WHERE code='DBG02'")
conn.close()
