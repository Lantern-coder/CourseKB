"""生成 S1/S2 新增页面截图（个人中心、课程编辑），并刷新统计页数据截图。

需要 Flask 已在 http://127.0.0.1:5000 运行。
注意：页面依赖的 bootstrap CDN 在离线环境不可达，因此不使用 networkidle 等待。
"""
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_URL = "http://127.0.0.1:5000"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "screenshots"
OUT.mkdir(exist_ok=True)


def login(page, username, password="123456"):
    # 已登录时 /login 会重定向到课程中心，先清掉会话再登录。
    page.context.clear_cookies()
    page.goto(f"{BASE_URL}/login", wait_until="domcontentloaded")
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    page.click('button:has-text("进入系统")')
    page.wait_for_load_state("domcontentloaded")
    page.wait_for_timeout(1200)


def shot(page, path, name):
    page.goto(f"{BASE_URL}{path}", wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    page.screenshot(path=str(OUT / name), full_page=True)
    print("saved", name)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(
            viewport={"width": 1440, "height": 950},
            device_scale_factor=2,
            locale="zh-CN",
        )

        login(page, "t_wang")
        shot(page, "/profile", "18-profile.png")
        shot(page, "/courses/1/edit", "19-teacher-course-edit.png")
        shot(page, "/stats", "04-stats.png")
        shot(page, "/stats", "13-stats-with-materials.png")
        shot(page, "/stats", "17-stats-with-qa.png")

        login(page, "s_zhang")
        shot(page, "/profile", "20-student-profile.png")

        browser.close()


if __name__ == "__main__":
    main()
