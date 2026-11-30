"""生成 S3 资料管理页面截图（需要 Flask 已运行）。"""
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_URL = "http://127.0.0.1:5000"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "screenshots"
OUT.mkdir(exist_ok=True)


def login(page, username, password="123456"):
    page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    page.click('button:has-text("进入系统")')
    page.wait_for_load_state("domcontentloaded")


def shot(page, path, name):
    page.goto(f"{BASE_URL}{path}", wait_until="domcontentloaded")
    page.wait_for_timeout(1200)
    page.screenshot(path=str(OUT / name), full_page=True)
    print("saved", name, page.title())


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(
            viewport={"width": 1440, "height": 950},
            device_scale_factor=2,
            locale="zh-CN",
        )

        login(page, "t_wang")
        shot(page, "/courses/1", "08-teacher-materials.png")
        shot(page, "/courses/1/materials/upload", "09-teacher-upload.png")
        shot(page, "/materials/31/edit", "10-teacher-edit.png")
        shot(page, "/stats", "13-stats-with-materials.png")

        page.goto(f"{BASE_URL}/logout", wait_until="domcontentloaded")
        login(page, "s_zhang")
        shot(page, "/courses/1", "11-student-materials.png")
        shot(page, "/courses/1/materials/upload", "12-student-upload.png")

        browser.close()


if __name__ == "__main__":
    main()
