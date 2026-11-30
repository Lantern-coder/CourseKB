import json
import os
import re
import uuid
from pathlib import Path

import pymysql
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from auth import is_course_teacher, login_required, role_required
from config import Config
from db import close_db, query, query_one, transaction
from rag.indexer import index_material, sync_material_metadata
from rag.qa import answer_question
from rag.vector_store import get_store


class BusinessError(Exception):
    """可预期的业务异常，直接提示给用户。"""


app = Flask(__name__)
app.config.from_object(Config)
app.teardown_appcontext(close_db)


# ------------------------------------------------------------------
# 公共辅助
# ------------------------------------------------------------------
def _like(keyword):
    return f"%{keyword}%"


def _current_course(course_id):
    course = query_one("SELECT * FROM courses WHERE id = %s", (course_id,))
    if course is None:
        abort(404)
    return course


def _course_teachers(course_id):
    return query(
        """
        SELECT u.id, u.username, u.display_name, ct.is_owner
        FROM course_teachers ct
        JOIN users u ON u.id = ct.teacher_id
        WHERE ct.course_id = %s
        ORDER BY ct.is_owner DESC, u.display_name
        """,
        (course_id,),
    )


def _actual_enrolled(course_id):
    row = query_one(
        "SELECT COUNT(*) AS n FROM enrollments WHERE course_id = %s AND status = 'enrolled'",
        (course_id,),
    )
    return row["n"]


def _is_enrolled(course_id, student_id):
    row = query_one(
        "SELECT status FROM enrollments WHERE course_id = %s AND student_id = %s",
        (course_id, student_id),
    )
    return bool(row and row["status"] == "enrolled")


def _can_access_course(course_id):
    if session["role"] == "teacher":
        return is_course_teacher(course_id, session["user_id"])
    return _is_enrolled(course_id, session["user_id"])


def _get_material(material_id):
    material = query_one(
        """
        SELECT m.*, u.display_name AS owner_name, u.role AS owner_role,
               c.name AS course_name, c.code AS course_code
        FROM materials m
        JOIN users u ON u.id = m.owner_id
        JOIN courses c ON c.id = m.course_id
        WHERE m.id = %s
        """,
        (material_id,),
    )
    if material is None:
        abort(404)
    return material


def _can_view_material(material):
    """先校验课程访问权，再校验资料可见性，防止退课后绕过页面直接访问 URL。"""
    if session["role"] == "teacher":
        if not is_course_teacher(material["course_id"], session["user_id"]):
            return False
    elif not _is_enrolled(material["course_id"], session["user_id"]):
        return False

    return material["owner_id"] == session["user_id"] or material["visibility"] == "public"


def _can_manage_material(material):
    """管理操作与下载采用相同的课程权限前提。"""
    if material["status"] != "active":
        return False
    if session["role"] == "teacher":
        return material["visibility"] == "public" and is_course_teacher(
            material["course_id"], session["user_id"]
        )
    return (
        material["owner_id"] == session["user_id"]
        and material["visibility"] == "private"
        and _is_enrolled(material["course_id"], session["user_id"])
    )


def _validate_filename(filename):
    name = Path(filename).name.strip()
    if not name:
        raise BusinessError("请选择要上传的文件")
    if len(name) > 255:
        raise BusinessError("文件名过长，请重命名后再上传")
    ext = Path(name).suffix.lower()
    if ext not in Config.ALLOWED_EXTENSIONS:
        allowed = "、".join(sorted(Config.ALLOWED_EXTENSIONS))
        raise BusinessError(f"不支持的文件类型 {ext or '（无扩展名）'}，仅允许 {allowed}")
    return name, ext


def _save_upload(file_storage, course_id, ext):
    stored_rel = f"{course_id}/{uuid.uuid4().hex}{ext}"
    dest = Config.UPLOAD_DIR / stored_rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    file_storage.save(dest)
    size = dest.stat().st_size
    if size == 0:
        dest.unlink(missing_ok=True)
        raise BusinessError("上传的文件为空")
    if size > Config.MAX_CONTENT_LENGTH:
        dest.unlink(missing_ok=True)
        raise BusinessError(f"文件超过 {Config.MAX_UPLOAD_MB}MB 限制")
    return stored_rel, dest, size


# ------------------------------------------------------------------
# 登录 / 退出
# ------------------------------------------------------------------
@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("courses"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        user = query_one("SELECT * FROM users WHERE username = %s", (username,))
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("用户名或密码错误，请重新输入", "danger")
            return render_template("login.html", username=username), 401

        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session["display_name"] = user["display_name"]
        session["role"] = user["role"]
        flash(f"欢迎回来，{user['display_name']}", "success")
        return redirect(url_for("courses"))

    return render_template("login.html", username="")


@app.get("/logout")
def logout():
    session.clear()
    flash("已安全退出", "info")
    return redirect(url_for("login"))


# ------------------------------------------------------------------
# 个人信息维护
# ------------------------------------------------------------------
@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user = query_one("SELECT * FROM users WHERE id = %s", (session["user_id"],))
    if user is None:
        session.clear()
        abort(404)

    form = {
        "display_name": user["display_name"],
        "current_password": "",
        "new_password": "",
        "confirm_password": "",
    }
    if request.method == "POST":
        form.update(
            {
                "display_name": request.form.get("display_name", "").strip(),
                "current_password": request.form.get("current_password", ""),
                "new_password": request.form.get("new_password", ""),
                "confirm_password": request.form.get("confirm_password", ""),
            }
        )
        try:
            if not 2 <= len(form["display_name"]) <= 50:
                raise BusinessError("显示姓名长度需在 2–50 个字符之间")

            changing_password = any(
                form[key] for key in ("current_password", "new_password", "confirm_password")
            )
            if changing_password:
                if not all(
                    form[key] for key in ("current_password", "new_password", "confirm_password")
                ):
                    raise BusinessError("修改密码时，当前密码、新密码和确认密码都要填写")
                if not check_password_hash(user["password_hash"], form["current_password"]):
                    raise BusinessError("当前密码不正确")
                if not 8 <= len(form["new_password"]) <= 72:
                    raise BusinessError("新密码长度需在 8–72 个字符之间")
                if form["new_password"] != form["confirm_password"]:
                    raise BusinessError("两次输入的新密码不一致")
                if form["new_password"] == form["current_password"]:
                    raise BusinessError("新密码不能与当前密码相同")

            with transaction() as cur:
                if changing_password:
                    cur.execute(
                        """
                        UPDATE users SET display_name = %s, password_hash = %s WHERE id = %s
                        """,
                        (
                            form["display_name"],
                            generate_password_hash(form["new_password"]),
                            session["user_id"],
                        ),
                    )
                else:
                    cur.execute(
                        "UPDATE users SET display_name = %s WHERE id = %s",
                        (form["display_name"], session["user_id"]),
                    )

            session["display_name"] = form["display_name"]
            flash(
                "个人信息和登录密码已更新" if changing_password else "个人信息已更新",
                "success",
            )
            return redirect(url_for("profile"))
        except BusinessError as exc:
            flash(str(exc), "danger")
            return render_template("profile.html", user=user, form=form), 400
        except pymysql.MySQLError:
            app.logger.exception("个人信息更新失败")
            flash("保存失败：数据库异常，请稍后重试", "danger")
            return render_template("profile.html", user=user, form=form), 500

    return render_template("profile.html", user=user, form=form)


# ------------------------------------------------------------------
# 课程列表
# ------------------------------------------------------------------
@app.get("/")
def index():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return redirect(url_for("courses"))


@app.get("/courses")
@login_required
def courses():
    keyword = request.args.get("q", "").strip()
    scope = request.args.get("scope", "all").strip().lower()
    if scope not in {"all", "enrolled"}:
        scope = "all"
    uid = session["user_id"]

    if session["role"] == "teacher":
        where = "ct.teacher_id = %s"
        params = [uid]
        if keyword:
            where += " AND (c.name LIKE %s OR c.code LIKE %s)"
            params += [_like(keyword), _like(keyword)]
        rows = query(
            f"""
            SELECT c.*,
                   GROUP_CONCAT(DISTINCT u.display_name ORDER BY u.display_name SEPARATOR '、') AS teacher_names,
                   (SELECT COUNT(*) FROM enrollments e2
                     WHERE e2.course_id = c.id AND e2.status = 'enrolled') AS actual_count
            FROM courses c
            JOIN course_teachers ct ON ct.course_id = c.id
            JOIN users u ON u.id = ct.teacher_id
            WHERE {where}
            GROUP BY c.id
            ORDER BY c.id
            """,
            tuple(params),
        )
    else:
        where = "e.status = 'enrolled'" if scope == "enrolled" else "1 = 1"
        params = [uid]
        if keyword:
            where += " AND (c.name LIKE %s OR c.code LIKE %s)"
            params += [_like(keyword), _like(keyword)]
        rows = query(
            f"""
            SELECT c.*,
                   GROUP_CONCAT(DISTINCT u.display_name ORDER BY u.display_name SEPARATOR '、') AS teacher_names,
                   e.status AS my_status,
                   (SELECT COUNT(*) FROM enrollments e2
                     WHERE e2.course_id = c.id AND e2.status = 'enrolled') AS actual_count
            FROM courses c
            LEFT JOIN course_teachers ct ON ct.course_id = c.id
            LEFT JOIN users u ON u.id = ct.teacher_id
            LEFT JOIN enrollments e ON e.course_id = c.id AND e.student_id = %s
            WHERE {where}
            GROUP BY c.id, e.status
            ORDER BY c.id
            """,
            tuple(params),
        )

    return render_template("courses.html", courses=rows, keyword=keyword, scope=scope)


# ------------------------------------------------------------------
# 课程详情
# ------------------------------------------------------------------
@app.get("/courses/<int:course_id>")
@login_required
def course_detail(course_id):
    course = _current_course(course_id)
    teachers = _course_teachers(course_id)
    actual_count = _actual_enrolled(course_id)
    can_access = _can_access_course(course_id)
    material_keyword = request.args.get("mq", "").strip()[:50]
    material_type = request.args.get("mtype", "").strip().lower()
    if material_type not in {"pdf", "docx", "pptx", "txt", "md"}:
        material_type = ""

    if can_access:
        params = [course_id, session["user_id"]]
        extra = ""
        if material_keyword:
            extra += " AND (m.title LIKE %s OR m.original_name LIKE %s)"
            params += [f"%{material_keyword}%", f"%{material_keyword}%"]
        if material_type:
            extra += " AND LOWER(m.original_name) LIKE %s"
            params.append(f"%.{material_type}")
        materials = query(
            f"""
            SELECT m.*, u.display_name AS owner_name, u.role AS owner_role
            FROM materials m
            JOIN users u ON u.id = m.owner_id
            WHERE m.course_id = %s AND m.status = 'active'
              AND (m.owner_id = %s OR m.visibility = 'public')
              {extra}
            ORDER BY m.created_at DESC
            """,
            tuple(params),
        )
    else:
        materials = []

    my_enrollment = None
    roster = []
    manages = False

    if session["role"] == "student":
        my_enrollment = query_one(
            """
            SELECT status, enrolled_at, dropped_at
            FROM enrollments
            WHERE course_id = %s AND student_id = %s
            """,
            (course_id, session["user_id"]),
        )
    else:
        manages = is_course_teacher(course_id, session["user_id"])
        if manages:
            roster = query(
                """
                SELECT u.username, u.display_name, e.status, e.enrolled_at, e.dropped_at
                FROM enrollments e
                JOIN users u ON u.id = e.student_id
                WHERE e.course_id = %s
                ORDER BY e.status, e.enrolled_at
                """,
                (course_id,),
            )

    return render_template(
        "course_detail.html",
        course=course,
        teachers=teachers,
        actual_count=actual_count,
        materials=materials,
        my_enrollment=my_enrollment,
        roster=roster,
        manages=manages,
        can_access=can_access,
        can_upload=can_access,
        material_keyword=material_keyword,
        material_type=material_type,
    )


# ------------------------------------------------------------------
# S3：课程资料（教师公共资料 / 学生私人笔记）
# ------------------------------------------------------------------
@app.route("/courses/<int:course_id>/materials/upload", methods=["GET", "POST"])
@login_required
def upload_material(course_id):
    course = _current_course(course_id)
    if session["role"] == "teacher":
        if not is_course_teacher(course_id, session["user_id"]):
            abort(403)
        visibility = "public"
        visibility_text = "公共资料：课程教师和已选课学生可见"
    else:
        if not _is_enrolled(course_id, session["user_id"]):
            abort(403)
        visibility = "private"
        visibility_text = "私人资料：仅你自己可见，教师也看不到"

    if request.method == "GET":
        return render_template(
            "material_upload.html",
            course=course,
            visibility=visibility,
            visibility_text=visibility_text,
            title_placeholder=(
                "例如：第 4 章 BCNF 与 3NF 课件"
                if session["role"] == "teacher"
                else "例如：我的 BCNF 复习笔记"
            ),
            max_upload_mb=Config.MAX_UPLOAD_MB,
        )

    file = request.files.get("file")
    title = request.form.get("title", "").strip()
    if len(title) > 200:
        flash("资料标题不能超过 200 个字符", "danger")
        return redirect(url_for("upload_material", course_id=course_id))

    try:
        if file is None or not file.filename:
            raise BusinessError("请选择要上传的文件")
        original_name, ext = _validate_filename(file.filename)
        if not title:
            title = Path(original_name).stem[:200] or "未命名资料"

        stored_rel, dest, size = _save_upload(file, course_id, ext)
        try:
            with transaction() as cur:
                cur.execute(
                    """
                    INSERT INTO materials
                        (course_id, owner_id, title, original_name, stored_path,
                         mime_type, size_bytes, visibility, status, index_status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'active', 'pending')
                    """,
                    (
                        course_id,
                        session["user_id"],
                        title,
                        original_name,
                        stored_rel,
                        (file.mimetype or "")[:100],
                        size,
                        visibility,
                    ),
                )
                material_id = cur.lastrowid
        except Exception:
            dest.unlink(missing_ok=True)
            raise

        ok, message, chunk_count = index_material(material_id)
        if ok:
            flash(f"《{title}》上传成功，{message}，现在可以被检索。", "success")
        else:
            flash(
                f"《{title}》文件已保存，但自动索引失败：{message}。"
                "可在资料列表中点击“重建索引”重试。",
                "warning",
            )
    except BusinessError as exc:
        flash(str(exc), "danger")
    except pymysql.MySQLError:
        app.logger.exception("上传资料数据库异常")
        flash("上传失败：数据库写入异常，请稍后重试", "danger")
    except Exception as exc:
        app.logger.exception("上传资料失败")
        flash(f"上传失败：{exc}", "danger")

    return redirect(url_for("course_detail", course_id=course_id))


@app.route("/materials/<int:material_id>/edit", methods=["GET", "POST"])
@login_required
def edit_material(material_id):
    material = _get_material(material_id)
    if not _can_manage_material(material):
        abort(403)

    if request.method == "GET":
        return render_template("material_edit.html", material=material)

    title = request.form.get("title", "").strip()
    if not title or len(title) > 200:
        flash("资料标题不能为空，且不能超过 200 个字符", "danger")
        return redirect(url_for("edit_material", material_id=material_id))

    file = request.files.get("file")
    replacing = bool(file and file.filename)

    try:
        old_path = Config.UPLOAD_DIR / material["stored_path"]
        if replacing:
            original_name, ext = _validate_filename(file.filename)
            stored_rel, dest, size = _save_upload(file, material["course_id"], ext)
            try:
                replacement = {
                    "title": title,
                    "original_name": original_name,
                    "stored_path": stored_rel,
                    "mime_type": (file.mimetype or "")[:100],
                    "size_bytes": size,
                }
                ok, message, _ = index_material(material_id, replacement=replacement)
                if ok:
                    # 只有数据库与向量映射都切换成功后，才清理旧文件。
                    try:
                        old_path.unlink(missing_ok=True)
                    except OSError:
                        app.logger.exception("旧文件清理失败，新文件与索引已经生效")
                    flash(f"资料已更新，{message}。", "success")
                else:
                    dest.unlink(missing_ok=True)
                    flash(f"本次替换未生效，原文件已保留。{message}", "warning")
            except Exception:
                dest.unlink(missing_ok=True)
                raise
        else:
            with transaction() as cur:
                cur.execute(
                    "UPDATE materials SET title = %s WHERE id = %s AND status = 'active'",
                    (title, material_id),
                )
            try:
                sync_material_metadata(material_id)
                flash("资料标题已更新，SeekDB 元数据已同步", "success")
            except Exception:
                app.logger.exception("SeekDB 标题元数据同步失败")
                flash("资料标题已更新；向量元数据同步失败，可通过重建索引修复", "warning")
    except BusinessError as exc:
        flash(str(exc), "danger")
    except Exception as exc:
        app.logger.exception("修改资料失败")
        flash(f"修改失败：{exc}", "danger")

    return redirect(url_for("course_detail", course_id=material["course_id"]))


@app.get("/materials/<int:material_id>/download")
@login_required
def download_material(material_id):
    material = _get_material(material_id)
    if material["status"] != "active":
        abort(404)
    if not _can_view_material(material):
        abort(403)

    path = Config.UPLOAD_DIR / material["stored_path"]
    if not path.is_file():
        abort(404)
    return send_file(path, as_attachment=True, download_name=material["original_name"])


@app.post("/materials/<int:material_id>/delete")
@login_required
def delete_material(material_id):
    material = _get_material(material_id)
    if not _can_manage_material(material):
        abort(403)

    chunks = query(
        "SELECT vector_id FROM doc_chunks WHERE material_id = %s",
        (material_id,),
    )
    vector_ids = [row["vector_id"] for row in chunks]

    with transaction() as cur:
        cur.execute("DELETE FROM doc_chunks WHERE material_id = %s", (material_id,))
        cur.execute(
            """
            UPDATE materials
            SET status = 'deleted', chunk_count = 0, index_status = 'pending',
                index_error = NULL
            WHERE id = %s
            """,
            (material_id,),
        )

    try:
        get_store().delete_ids(vector_ids)
    except Exception:
        app.logger.exception("删除向量失败，检索时将按状态过滤")

    path = Config.UPLOAD_DIR / material["stored_path"]
    path.unlink(missing_ok=True)
    flash(f"《{material['title']}》已删除，检索索引同步移除。", "success")
    return redirect(url_for("course_detail", course_id=material["course_id"]))


@app.post("/materials/<int:material_id>/reindex")
@login_required
def reindex_material(material_id):
    material = _get_material(material_id)
    if not _can_manage_material(material):
        abort(403)

    ok, message, _ = index_material(material_id)
    flash(message, "success" if ok else "danger")
    return redirect(url_for("course_detail", course_id=material["course_id"]))


# ------------------------------------------------------------------
# 选课：行锁 + 事务 + 唯一键
# ------------------------------------------------------------------
@app.post("/courses/<int:course_id>/enroll")
@role_required("student")
def enroll(course_id):
    try:
        with transaction() as cur:
            cur.execute(
                "SELECT capacity, enrolled_count, status FROM courses WHERE id = %s FOR UPDATE",
                (course_id,),
            )
            course = cur.fetchone()
            if course is None:
                raise BusinessError("课程不存在")

            if course["status"] != "open":
                raise BusinessError("课程未开放选课")

            cur.execute(
                """
                SELECT status FROM enrollments
                WHERE course_id = %s AND student_id = %s
                """,
                (course_id, session["user_id"]),
            )
            existing = cur.fetchone()

            if existing and existing["status"] == "enrolled":
                raise BusinessError("你已经选过这门课，不能重复选课")

            if course["enrolled_count"] >= course["capacity"]:
                raise BusinessError("课程容量已满，暂时无法选课")

            if existing:
                cur.execute(
                    """
                    UPDATE enrollments
                    SET status = 'enrolled', enrolled_at = NOW(), dropped_at = NULL
                    WHERE course_id = %s AND student_id = %s
                    """,
                    (course_id, session["user_id"]),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO enrollments (course_id, student_id, status)
                    VALUES (%s, %s, 'enrolled')
                    """,
                    (course_id, session["user_id"]),
                )

            cur.execute(
                "UPDATE courses SET enrolled_count = enrolled_count + 1 WHERE id = %s",
                (course_id,),
            )

        flash("选课成功，课程已加入你的课表", "success")
    except pymysql.err.IntegrityError:
        flash("选课失败：唯一约束拦截了重复选课", "warning")
    except BusinessError as exc:
        flash(str(exc), "danger")
    except pymysql.MySQLError:
        app.logger.exception("选课数据库异常")
        flash("选课失败：数据库繁忙，请稍后重试", "danger")

    return redirect(url_for("course_detail", course_id=course_id))


# ------------------------------------------------------------------
# 退课：行锁 + 事务，保留选课历史
# ------------------------------------------------------------------
@app.post("/courses/<int:course_id>/drop")
@role_required("student")
def drop(course_id):
    try:
        with transaction() as cur:
            cur.execute(
                "SELECT enrolled_count FROM courses WHERE id = %s FOR UPDATE",
                (course_id,),
            )
            course = cur.fetchone()
            if course is None:
                raise BusinessError("课程不存在")

            cur.execute(
                """
                SELECT status FROM enrollments
                WHERE course_id = %s AND student_id = %s
                FOR UPDATE
                """,
                (course_id, session["user_id"]),
            )
            existing = cur.fetchone()
            if existing is None or existing["status"] != "enrolled":
                raise BusinessError("你尚未选中这门课，无法退课")

            cur.execute(
                """
                UPDATE enrollments
                SET status = 'dropped', dropped_at = NOW()
                WHERE course_id = %s AND student_id = %s
                """,
                (course_id, session["user_id"]),
            )
            cur.execute(
                "UPDATE courses SET enrolled_count = GREATEST(enrolled_count - 1, 0) WHERE id = %s",
                (course_id,),
            )

        flash("退课成功，已恢复课程名额", "success")
    except BusinessError as exc:
        flash(str(exc), "danger")
    except pymysql.MySQLError:
        app.logger.exception("退课数据库异常")
        flash("退课失败：数据库繁忙，请稍后重试", "danger")

    return redirect(url_for("course_detail", course_id=course_id))


# ------------------------------------------------------------------
# 教师建课
# ------------------------------------------------------------------
@app.route("/courses/create", methods=["GET", "POST"])
@role_required("teacher")
def create_course():
    if request.method == "GET":
        return render_template("course_create.html", form={})

    form = {
        "code": request.form.get("code", "").strip().upper(),
        "name": request.form.get("name", "").strip(),
        "credit": request.form.get("credit", "3.0").strip(),
        "capacity": request.form.get("capacity", "50").strip(),
        "description": request.form.get("description", "").strip(),
    }

    try:
        if not re.fullmatch(r"[A-Z0-9-]{2,30}", form["code"]):
            raise BusinessError("课程号只能包含字母、数字和短横线，长度 2–30")
        if not (2 <= len(form["name"]) <= 100):
            raise BusinessError("课程名称长度需在 2–100 个字符之间")

        try:
            credit = float(form["credit"])
            capacity = int(form["capacity"])
        except ValueError as exc:
            raise BusinessError("学分或容量不是合法数字") from exc

        if not 0.5 <= credit <= 10:
            raise BusinessError("学分需在 0.5–10 之间")
        if not 1 <= capacity <= 500:
            raise BusinessError("容量需在 1–500 之间")

        with transaction() as cur:
            cur.execute(
                """
                INSERT INTO courses (code, name, credit, capacity, enrolled_count, description)
                VALUES (%s, %s, %s, %s, 0, %s)
                """,
                (form["code"], form["name"], credit, capacity, form["description"]),
            )
            course_id = cur.lastrowid
            cur.execute(
                """
                INSERT INTO course_teachers (course_id, teacher_id, is_owner)
                VALUES (%s, %s, 1)
                """,
                (course_id, session["user_id"]),
            )

        flash(f"课程「{form['name']}」创建成功", "success")
        return redirect(url_for("course_detail", course_id=course_id))

    except pymysql.err.IntegrityError:
        flash(f"课程号 {form['code']} 已存在，请换一个", "danger")
    except BusinessError as exc:
        flash(str(exc), "danger")
    except pymysql.MySQLError:
        app.logger.exception("建课数据库异常")
        flash("建课失败：数据库繁忙，请稍后重试", "danger")

    return render_template("course_create.html", form=form), 400


# ------------------------------------------------------------------
# 教师编辑课程：容量行锁 + 实际人数约束 + 开放状态
# ------------------------------------------------------------------
@app.route("/courses/<int:course_id>/edit", methods=["GET", "POST"])
@role_required("teacher")
def edit_course(course_id):
    course = _current_course(course_id)
    if not is_course_teacher(course_id, session["user_id"]):
        abort(403)

    form = {
        "code": course["code"],
        "name": course["name"],
        "credit": str(course["credit"]),
        "capacity": str(course["capacity"]),
        "description": course["description"] or "",
        "status": course["status"],
    }
    if request.method == "GET":
        return render_template("course_edit.html", course=course, form=form)

    form.update(
        {
            "name": request.form.get("name", "").strip(),
            "credit": request.form.get("credit", "3.0").strip(),
            "capacity": request.form.get("capacity", "50").strip(),
            "description": request.form.get("description", "").strip(),
            "status": request.form.get("status", "open").strip(),
        }
    )

    try:
        if not 2 <= len(form["name"]) <= 100:
            raise BusinessError("课程名称长度需在 2–100 个字符之间")
        if len(form["description"]) > 5000:
            raise BusinessError("课程简介不能超过 5000 个字符")
        if form["status"] not in {"open", "closed"}:
            raise BusinessError("课程状态不合法")
        try:
            credit = float(form["credit"])
            capacity = int(form["capacity"])
        except ValueError as exc:
            raise BusinessError("学分或容量不是合法数字") from exc
        if not 0.5 <= credit <= 10:
            raise BusinessError("学分需在 0.5–10 之间")
        if not 1 <= capacity <= 500:
            raise BusinessError("容量需在 1–500 之间")

        with transaction() as cur:
            cur.execute(
                """
                SELECT c.enrolled_count,
                       (SELECT COUNT(*) FROM enrollments e
                        WHERE e.course_id = c.id AND e.status = 'enrolled') AS actual_count
                FROM courses c WHERE c.id = %s FOR UPDATE
                """,
                (course_id,),
            )
            locked = cur.fetchone()
            if locked is None:
                raise BusinessError("课程不存在")
            if capacity < locked["actual_count"]:
                raise BusinessError(
                    f"容量不能小于当前实际选课人数 {locked['actual_count']} 人"
                )
            cur.execute(
                """
                UPDATE courses
                SET name = %s, credit = %s, capacity = %s, description = %s,
                    status = %s, enrolled_count = %s
                WHERE id = %s
                """,
                (
                    form["name"],
                    credit,
                    capacity,
                    form["description"],
                    form["status"],
                    locked["actual_count"],
                    course_id,
                ),
            )

        flash("课程资料与选课设置已更新", "success")
        return redirect(url_for("course_detail", course_id=course_id))
    except BusinessError as exc:
        flash(str(exc), "danger")
        return render_template("course_edit.html", course=course, form=form), 400
    except pymysql.MySQLError:
        app.logger.exception("编辑课程数据库异常")
        flash("课程保存失败：数据库异常，请稍后重试", "danger")
        return render_template("course_edit.html", course=course, form=form), 500


# ------------------------------------------------------------------
# S4：课程 RAG 问答
# ------------------------------------------------------------------
def _load_citations(value):
    if not value:
        return []
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return []
    return value


@app.route("/courses/<int:course_id>/qa", methods=["GET", "POST"])
@role_required("student")
def course_qa(course_id):
    course = _current_course(course_id)
    if not _is_enrolled(course_id, session["user_id"]):
        abort(403)

    if request.method == "POST":
        question = request.form.get("question", "").strip()
        if len(question) < 2:
            flash("请输入要提问的问题", "danger")
            return redirect(url_for("course_qa", course_id=course_id))
        if len(question) > 500:
            flash("问题太长，请控制在 500 字以内", "danger")
            return redirect(url_for("course_qa", course_id=course_id))

        try:
            result = answer_question(question, course_id, session["user_id"])
        except Exception:
            app.logger.exception("RAG 问答失败")
            flash("问答失败：检索或生成过程异常，请稍后重试", "danger")
            return redirect(url_for("course_qa", course_id=course_id))

        citations_json = json.dumps(result["citations"], ensure_ascii=False)
        with transaction() as cur:
            cur.execute(
                """
                INSERT INTO qa_records
                    (student_id, course_id, question, answer, answer_mode,
                     model_name, citations, latency_ms)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    session["user_id"],
                    course_id,
                    question,
                    result["answer"],
                    result["mode"],
                    result["model"],
                    citations_json,
                    result["latency_ms"],
                ),
            )
            qa_id = cur.lastrowid

        flash(f"回答已生成，耗时 {result['latency_ms']} ms", "success")
        return redirect(url_for("course_qa", course_id=course_id, qid=qa_id))

    record = None
    qid = request.args.get("qid", type=int)
    if qid:
        row = query_one(
            """
            SELECT * FROM qa_records
            WHERE id = %s AND student_id = %s AND course_id = %s
            """,
            (qid, session["user_id"], course_id),
        )
        if row is None:
            abort(404)
        record = dict(row)
        record["citations"] = _load_citations(row["citations"])

    history = query(
        """
        SELECT id, question, answer_mode, model_name, latency_ms, created_at,
               JSON_LENGTH(citations) AS citation_count
        FROM qa_records
        WHERE student_id = %s AND course_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT 10
        """,
        (session["user_id"], course_id),
    )

    return render_template(
        "course_qa.html",
        course=course,
        record=record,
        history=history,
        has_api_key=bool((Config.DEEPSEEK_API_KEY or "").strip()),
        top_k=Config.RAG_TOP_K,
        max_distance=Config.RAG_MAX_DISTANCE,
    )


# ------------------------------------------------------------------
# 统计
# ------------------------------------------------------------------
@app.get("/stats")
@login_required
def stats():
    totals = query_one(
        """
        SELECT
          (SELECT COUNT(*) FROM users WHERE role = 'student') AS students,
          (SELECT COUNT(*) FROM users WHERE role = 'teacher') AS teachers,
          (SELECT COUNT(*) FROM courses) AS courses,
          (SELECT COUNT(*) FROM enrollments WHERE status = 'enrolled') AS enrollments,
          (SELECT COUNT(*) FROM materials WHERE status = 'active') AS materials,
          (SELECT COUNT(*) FROM doc_chunks) AS chunks,
          (SELECT COUNT(*) FROM qa_records) AS qa
        """
    )

    if session["role"] == "teacher":
        course_rows = query(
            """
            SELECT c.id, c.code, c.name, c.capacity, c.enrolled_count,
                   (SELECT COUNT(*) FROM enrollments e
                     WHERE e.course_id = c.id AND e.status = 'enrolled') AS actual_count,
                   (SELECT COUNT(*) FROM materials m
                     WHERE m.course_id = c.id AND m.status = 'active') AS material_count,
                   (SELECT COUNT(*) FROM doc_chunks dc
                     JOIN materials m2 ON m2.id = dc.material_id
                     WHERE m2.course_id = c.id AND m2.status = 'active') AS chunk_count,
                   (SELECT COUNT(*) FROM qa_records q WHERE q.course_id = c.id) AS qa_count
            FROM courses c
            WHERE EXISTS (
                SELECT 1 FROM course_teachers ct
                WHERE ct.course_id = c.id AND ct.teacher_id = %s
            )
            ORDER BY c.id
            """,
            (session["user_id"],),
        )
    else:
        course_rows = query(
            """
            SELECT c.id, c.code, c.name, c.capacity, c.enrolled_count,
                   (SELECT COUNT(*) FROM enrollments e
                     WHERE e.course_id = c.id AND e.status = 'enrolled') AS actual_count,
                   (SELECT COUNT(*) FROM materials m
                     WHERE m.course_id = c.id AND m.status = 'active') AS material_count,
                   (SELECT COUNT(*) FROM doc_chunks dc
                     JOIN materials m2 ON m2.id = dc.material_id
                     WHERE m2.course_id = c.id AND m2.status = 'active') AS chunk_count,
                   (SELECT COUNT(*) FROM qa_records q WHERE q.course_id = c.id) AS qa_count
            FROM courses c
            WHERE c.status = 'open'
            ORDER BY c.id
            """
        )

    return render_template("stats.html", totals=totals, course_rows=course_rows)


# ------------------------------------------------------------------
# 错误页
# ------------------------------------------------------------------
@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html", code=403, title="没有权限", message="当前账号不能执行这个操作。"), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", code=404, title="页面不存在", message="你访问的课程或页面不存在。"), 404


@app.errorhandler(413)
def too_large(_error):
    return render_template("error.html", code=413, title="文件太大", message=f"单个文件不能超过 {Config.MAX_UPLOAD_MB}MB。"), 413


@app.errorhandler(500)
def server_error(error):
    app.logger.exception("服务器异常: %s", error)
    return render_template("error.html", code=500, title="服务器异常", message="操作没有完成，请稍后重试。"), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=os.getenv("FLASK_DEBUG", "1") == "1")
