#!/usr/bin/env bash
# CourseKB 环境自检与初始化（给第一次在本机运行这个项目的人）
#
#   bash scripts/bootstrap.sh --check       只体检，不改任何东西
#   bash scripts/bootstrap.sh               装依赖 -> 下模型 -> 初始化数据库
#   bash scripts/bootstrap.sh --skip-model  跳过模型下载（已经手动放好模型时用）
#
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

CHECK_ONLY=0
SKIP_MODEL=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    --skip-model) SKIP_MODEL=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "未知参数：$arg（可用 --check / --skip-model）"; exit 1 ;;
  esac
done

MODEL_DIR="${EMBED_MODEL_PATH:-}"
if [ -z "$MODEL_DIR" ] && [ -f .env ]; then
  MODEL_DIR="$(grep -E '^EMBED_MODEL_PATH=' .env | cut -d= -f2- || true)"
fi
MODEL_DIR="${MODEL_DIR:-$HOME/seekdb-labs/models/bge-small-zh-v1.5}"

FAIL=0
green() { printf '  \033[32m✓\033[0m %s\n' "$*"; }
red()   { printf '  \033[31m✗\033[0m %s\n' "$*"; FAIL=$((FAIL + 1)); }
warn()  { printf '  \033[33m!\033[0m %s\n' "$*"; }
title() { printf '\n\033[1m%s\033[0m\n' "$*"; }

title "1. 操作系统与 Python"
if [ "$(uname -s)" = "Linux" ]; then
  if grep -qi microsoft /proc/version 2>/dev/null; then
    green "Linux（WSL2）"
  else
    green "Linux"
  fi
else
  red "当前不是 Linux：pyseekdb 需要 Linux 环境，Windows 请先装 WSL2"
fi

if command -v python3 >/dev/null 2>&1; then
  PYVER="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
  if python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
    green "python3 ${PYVER}"
  else
    red "python3 ${PYVER} 版本过低（需要 3.10+）"
  fi
else
  red "未找到 python3"
fi

if [ -x .venv/bin/python ]; then
  green ".venv 已存在"
else
  warn ".venv 不存在，正式运行时会自动创建"
fi

title "2. Python 依赖"
if [ -x .venv/bin/python ]; then
  for mod in flask pymysql dotenv pypdf docx pptx pyseekdb sentence_transformers openai requests; do
    if .venv/bin/python -c "import ${mod}" >/dev/null 2>&1; then
      green "依赖 ${mod}"
    else
      red "缺少依赖 ${mod}"
    fi
  done
else
  warn "跳过依赖检查（还没有 .venv）"
fi

title "3. BGE 向量模型"
if [ -f "${MODEL_DIR}/config.json" ]; then
  green "模型已就位：${MODEL_DIR}"
else
  red "模型缺失：${MODEL_DIR}"
  warn "可执行 bash scripts/bootstrap.sh 自动从镜像下载，或手动拷贝模型目录"
fi

title "4. MySQL 与业务库"
if ss -lnt 2>/dev/null | grep -q ':3306'; then
  green "3306 端口有服务监听"
else
  red "MySQL 未监听 3306（先 sudo service mysql start）"
fi

DB_STATE="SKIP"
if [ -x .venv/bin/python ]; then
  DB_STATE="$(.venv/bin/python - <<'PY' 2>/dev/null || true
import sys
sys.path.insert(0, ".")
try:
    from config import Config
    import pymysql
    conn = pymysql.connect(host=Config.DB_HOST, port=Config.DB_PORT,
                           user=Config.DB_USER, password=Config.DB_PASSWORD,
                           database=Config.DB_NAME, charset="utf8mb4")
except Exception as exc:
    print("FAIL:" + type(exc).__name__ + ":" + str(exc)[:70])
    raise SystemExit
try:
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM users")
        print("OK:" + str(cur.fetchone()[0]))
finally:
    conn.close()
PY
)"
  case "$DB_STATE" in
    OK:*) green "数据库可连接，users ${DB_STATE#OK:} 行" ;;
    FAIL:*) red "数据库连接失败：${DB_STATE#FAIL:}" ;;
    *) warn "无法判断数据库状态" ;;
  esac
fi

if [ "$CHECK_ONLY" = "1" ]; then
  title "体检结果"
  if [ "$FAIL" = "0" ]; then
    green "全部通过，可以直接 bash scripts/run.sh 启动"
  else
    red "有 ${FAIL} 项未通过，按上面的提示处理后再体检一次"
  fi
  exit 0
fi

title "5. 安装依赖"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  green "已创建 .venv"
fi
if ! .venv/bin/python -c "import torch" >/dev/null 2>&1; then
  echo "  安装 CPU 版 torch（避免下载 2GB 的 CUDA 版本）..."
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet torch --index-url https://download.pytorch.org/whl/cpu
  green "torch 安装完成"
fi
.venv/bin/pip install --quiet -r requirements.txt
green "requirements.txt 安装完成"

title "6. 下载 BGE 模型"
if [ "$SKIP_MODEL" = "1" ]; then
  warn "已跳过（--skip-model）"
elif [ -f "${MODEL_DIR}/config.json" ]; then
  green "模型已存在，跳过下载"
else
  mkdir -p "${MODEL_DIR}"
  echo "  从 HF 镜像下载 BAAI/bge-small-zh-v1.5 到 ${MODEL_DIR} ..."
  HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}" MODEL_DIR="${MODEL_DIR}" \
    .venv/bin/python - <<'PY'
import os
from huggingface_hub import snapshot_download
snapshot_download("BAAI/bge-small-zh-v1.5", local_dir=os.environ["MODEL_DIR"])
PY
  green "模型下载完成"
fi

title "7. 配置与初始化"
if [ -f .env ]; then
  green ".env 已存在"
else
  cp .env.example .env
  warn "已从 .env.example 生成 .env，请把 DB_PASSWORD 改成与 setup_mysql.sql 一致后再初始化"
  echo "  编辑方式：nano .env   或   code .env"
fi

if [ -x .venv/bin/python ]; then
  if .venv/bin/python - <<'PY' >/dev/null 2>&1
import sys
sys.path.insert(0, ".")
from config import Config
import pymysql
conn = pymysql.connect(host=Config.DB_HOST, port=Config.DB_PORT, user=Config.DB_USER,
                       password=Config.DB_PASSWORD, database=Config.DB_NAME, charset="utf8mb4")
with conn.cursor() as cur:
    cur.execute("SELECT 1 FROM users LIMIT 1")
conn.close()
PY
  then
    green "数据表已存在，跳过初始化"
  else
    if .venv/bin/python scripts/init_db.py; then
      green "建表并写入演示数据完成"
    else
      red "初始化失败：先确认 .env 的 DB_PASSWORD 与 scripts/setup_mysql.sql 一致"
      warn "建库命令：sudo mysql < scripts/setup_mysql.sql（先把文件里的 change-me 改成你的密码）"
    fi
  fi
fi

title "完成"
cat <<'TIP'
  启动：bash scripts/run.sh         （或 .venv/bin/python app.py）
  浏览器：http://localhost:5000
  登录：t_wang / 123456（教师）  s_zhang / 123456（学生）

  自检三套测试：
    .venv/bin/python scripts/smoke_test.py
    .venv/bin/python scripts/smoke_test_s3.py
    .venv/bin/python scripts/smoke_test_s4.py

  想接真实大模型回答：在 .env 填 DEEPSEEK_API_KEY 后重启，
  再跑 .venv/bin/python scripts/check_deepseek.py 确认输出 llm。
TIP
