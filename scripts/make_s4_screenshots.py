"""生成 S4 课程问答页面截图（需要 Flask 已运行，且目标 qid 的问答记录存在）。

用法：QA_QID=16 .venv/bin/python scripts/make_s4_screenshots.py
不传 QA_QID 时默认使用 qid=1。
"""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_URL = "http://127.0.0.1:5000"
QA_QID = os.getenv("QA_QID", "1")
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "screenshots"
OUT.mkdir(exist_ok=True)


def login(page, username, password="123456"):
    page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    page.click('button:has-text("进入系统")')
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(1000)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(
            viewport={"width": 1440, "height": 950},
            device_scale_factor=2,
            locale="zh-CN",
        )
        login(page, "s_zhang")
        page.goto(f"{BASE_URL}/courses/1/qa", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        page.screenshot(path=str(OUT / "14-qa-empty.png"), full_page=True)
        print("saved 14-qa-empty.png")

        page.goto(f"{BASE_URL}/courses/1/qa?qid={QA_QID}", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(OUT / "15-qa-answer.png"), full_page=True)
        print(f"saved 15-qa-answer.png (qid={QA_QID})")

        page.goto(f"{BASE_URL}/courses/1", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        page.screenshot(path=str(OUT / "16-student-qa-entry.png"), full_page=True)
        print("saved 16-student-qa-entry.png")

        teacher = browser.new_page(
            viewport={"width": 1440, "height": 950},
            device_scale_factor=2,
            locale="zh-CN",
        )
        login(teacher, "t_wang")
        teacher.goto(f"{BASE_URL}/stats", wait_until="domcontentloaded")
        teacher.wait_for_timeout(1200)
        teacher.screenshot(path=str(OUT / "17-stats-with-qa.png"), full_page=True)
        print("saved 17-stats-with-qa.png")
        browser.close()


if __name__ == "__main__":
    main()
