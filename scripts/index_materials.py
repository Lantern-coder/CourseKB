"""批量建立/重建资料索引。

用法：
    .venv/bin/python scripts/index_materials.py            # 处理 pending/failed
    .venv/bin/python scripts/index_materials.py --all      # 重建全部 active 资料
    .venv/bin/python scripts/index_materials.py --id 3     # 只处理一份
"""
import argparse
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

import pymysql

from config import Config
from rag.indexer import index_material


def connect():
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="重建全部 active 资料")
    parser.add_argument("--id", type=int, help="只处理指定 material_id")
    args = parser.parse_args()

    conn = connect()
    try:
        with conn.cursor() as cur:
            if args.id:
                cur.execute(
                    "SELECT id, title, index_status FROM materials WHERE id = %s",
                    (args.id,),
                )
            elif args.all:
                cur.execute(
                    "SELECT id, title, index_status FROM materials WHERE status = 'active' ORDER BY id"
                )
            else:
                cur.execute(
                    """
                    SELECT id, title, index_status FROM materials
                    WHERE status = 'active' AND index_status IN ('pending', 'failed')
                    ORDER BY id
                    """
                )
            rows = cur.fetchall()

        if not rows:
            print("没有需要索引的资料。")
            return

        print(f"待处理资料：{len(rows)} 份")
        success = 0
        for row in rows:
            print(f"\n[{row['id']}] {row['title']}（当前 {row['index_status']}）")
            ok, message, count = index_material(row["id"])
            print(("  OK  " if ok else "  FAIL") + f" {message}")
            success += 1 if ok else 0
        print(f"\n完成：{success}/{len(rows)} 成功")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
