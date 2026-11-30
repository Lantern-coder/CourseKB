import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    """应用配置：数据库连接与 Flask 基础配置。"""

    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me")

    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = int(os.getenv("DB_PORT", "3306"))
    DB_USER = os.getenv("DB_USER", "course_app")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "change-me")
    DB_NAME = os.getenv("DB_NAME", "course_kb")

    UPLOAD_DIR = BASE_DIR / "uploads"
    MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "100"))
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024  # 单文件上限，默认 100MB

    ALLOWED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".txt", ".md"}

    # RAG / 向量索引
    EMBED_MODEL_PATH = Path(
        os.getenv("EMBED_MODEL_PATH", str(Path.home() / "seekdb-labs" / "models" / "bge-small-zh-v1.5"))
    )
    SEEKDB_PATH = Path(os.getenv("SEEKDB_PATH", str(BASE_DIR / "data" / "course_kb.db")))
    SEEKDB_DATABASE = os.getenv("SEEKDB_DATABASE", "coursekb")
    SEEKDB_COLLECTION = os.getenv("SEEKDB_COLLECTION", "course_materials")
    VECTOR_DIM = 512
    CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "300"))
    CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "100"))
    MAX_CHUNKS_PER_MATERIAL = int(os.getenv("MAX_CHUNKS_PER_MATERIAL", "1000"))

    # S4 RAG 问答
    RAG_TOP_K = int(os.getenv("RAG_TOP_K", "6"))
    # BGE-small-zh + SeekDB L2：当前课程语料实测相关命中多在 0.76–0.95。
    # 设为负数可关闭距离过滤；部署新语料后应重新抽样校准。
    RAG_MAX_DISTANCE = float(os.getenv("RAG_MAX_DISTANCE", "1.0"))
    RAG_MAX_PER_MATERIAL = int(os.getenv("RAG_MAX_PER_MATERIAL", "2"))
    RAG_MAX_CONTEXT_CHARS = int(os.getenv("RAG_MAX_CONTEXT_CHARS", "600"))
    DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
    DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
    DEEPSEEK_TIMEOUT = int(os.getenv("DEEPSEEK_TIMEOUT", "60"))

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
