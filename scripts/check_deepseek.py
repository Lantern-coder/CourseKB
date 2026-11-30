#!/usr/bin/env python3
"""单独检查 CourseKB 的 DeepSeek 配置与真实调用，不输出 API Key。

用法：.venv/bin/python scripts/check_deepseek.py
返回：0=真实 LLM 成功；1=已配置但调用失败并降级；2=尚未配置 Key。
"""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from config import Config  # noqa: E402
from rag.generator import generate_answer  # noqa: E402


def main():
    print("DeepSeek Base URL：", Config.DEEPSEEK_BASE_URL)
    print("DeepSeek Model：", Config.DEEPSEEK_MODEL)
    configured = bool((Config.DEEPSEEK_API_KEY or "").strip())
    print("API Key 已配置：", configured)
    if not configured:
        print("\n请在项目 .env 中填写 DEEPSEEK_API_KEY，再重新运行本脚本。")
        return 2

    hit = {
        "course_name": "数据库系统原理",
        "course_code": "DB201",
        "title": "DeepSeek 配置检查资料",
        "visibility": "public",
        "owner_name": "系统检查",
        "chunk_no": 0,
        "content": "CourseKB 的 DeepSeek 配置检查已经成功。",
        "snippet": "CourseKB 的 DeepSeek 配置检查已经成功。",
        "distance": 0.0,
    }
    result = generate_answer("CourseKB 的 DeepSeek 配置检查是否成功？", [hit])
    print("\n实际生成模式：", result["mode"])
    print("实际模型：", result["model"])
    if result.get("note"):
        print("降级说明：", result["note"])
    print("回答：", result["answer"])

    if result["mode"] != "llm":
        print("\n检查未通过：本次没有真正使用 DeepSeek，请查看 Flask 日志中的 API 错误。")
        return 1

    print("\n检查通过：本次回答确实由 DeepSeek API 生成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
