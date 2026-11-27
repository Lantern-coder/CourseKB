#!/usr/bin/env bash
# 一键启动开发服务器：确保 MySQL 已启动，然后运行 Flask
set -e
cd "$(dirname "$0")/.."

if ! mysqladmin ping -h127.0.0.1 --silent 2>/dev/null; then
  echo "MySQL 未运行，尝试启动……"
  sudo service mysql start
fi

exec .venv/bin/python app.py
