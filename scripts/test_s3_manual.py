import sys
from pathlib import Path

import requests

BASE_URL = "http://127.0.0.1:5000"
ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "DB201_第4章_BCNF与3NF.md"


def login(username, password="123456"):
    session = requests.Session()
    response = session.post(
        f"{BASE_URL}/login",
        data={"username": username, "password": password},
        timeout=10,
    )
    assert response.status_code == 200, response.status_code
    return session


def upload(session, course_id, file_path, title):
    with open(file_path, "rb") as handle:
        response = session.post(
            f"{BASE_URL}/courses/{course_id}/materials/upload",
            data={"title": title},
            files={"file": (file_path.name, handle, "text/markdown")},
            timeout=300,
        )
    print("upload status:", response.status_code, "url:", response.url)
    return response


teacher = login("t_wang")
response = upload(teacher, 1, SAMPLE, "第 4 章 BCNF 与 3NF 课件")
text = response.text
print("has title:", "第 4 章 BCNF 与 3NF 课件" in text)
print("has indexed:", "已索引" in text or "块" in text)
print("has error flash:", "上传失败" in text or "索引失败" in text)
for line in text.splitlines():
    if "alert-" in line and ("上传" in line or "索引" in line):
        print(line.strip()[:300])
