from functools import wraps

from flask import abort, flash, redirect, session, url_for

from db import query_one


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("请先登录", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("请先登录", "warning")
                return redirect(url_for("login"))
            if session.get("role") not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def is_course_teacher(course_id, teacher_id):
    row = query_one(
        "SELECT 1 FROM course_teachers WHERE course_id = %s AND teacher_id = %s",
        (course_id, teacher_id),
    )
    return row is not None


def current_user():
    return {
        "id": session.get("user_id"),
        "role": session.get("role"),
        "display_name": session.get("display_name"),
        "username": session.get("username"),
    }
