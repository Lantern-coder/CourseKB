from contextlib import contextmanager

import pymysql
from flask import current_app, g


def get_db():
    """每个请求复用一个 PyMySQL 连接。"""
    if "db" not in g:
        g.db = pymysql.connect(
            host=current_app.config["DB_HOST"],
            port=current_app.config["DB_PORT"],
            user=current_app.config["DB_USER"],
            password=current_app.config["DB_PASSWORD"],
            database=current_app.config["DB_NAME"],
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
        )
    return g.db


def close_db(_exc=None):
    """请求结束时关闭连接。"""
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def query(sql, params=None):
    with get_db().cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()


def query_one(sql, params=None):
    with get_db().cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchone()


@contextmanager
def transaction():
    """显式事务：异常回滚，正常提交。

    用法：
        with transaction() as cur:
            cur.execute(...)
    """
    conn = get_db()
    conn.begin()
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
