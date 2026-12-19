"""Teacher console: pages + management APIs."""
from __future__ import annotations

import hmac
import logging
import secrets
import time
from functools import wraps
from typing import Any, Callable

from flask import (
    Blueprint,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.extensions import socketio
from app.routes import RateLimiter
from app.store import hash_password

admin_bp = Blueprint("admin", __name__, template_folder=None)
admin_limiter = RateLimiter(8, 60)


def _cfg():
    return current_app.extensions["config"]


def _store():
    return current_app.extensions["store"]


def _battle():
    return current_app.extensions["battle"]


def _json() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return request.form.to_dict() or {}


def admin_required(fn: Callable) -> Callable:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if not session.get("admin"):
            if "/api/" in request.path:
                return jsonify(ok=False, message="请先登录老师端"), 401
            return redirect(url_for("admin.admin_login"))
        return fn(*args, **kwargs)

    return wrapper


def csrf_required(fn: Callable) -> Callable:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        token = request.headers.get("X-CSRF-Token") or request.form.get("csrf")
        expected = session.get("csrf", "")
        if not token or not expected or not hmac.compare_digest(str(token), str(expected)):
            return jsonify(ok=False, message="页面已过期，请刷新后重试"), 403
        return fn(*args, **kwargs)

    return wrapper


# ------------------------------------------------------------------ pages
@admin_bp.route("/login/", methods=["GET", "POST"])
def admin_login():
    if request.method == "GET":
        if session.get("admin"):
            return redirect(url_for("admin.dashboard"))
        cfg = _cfg()
        return render_template(
            "admin/login.html",
            username=None,
            prefill_password=(cfg.admin_password if cfg.admin_password == "admin123" else ""),
            error=None,
        )
    data = _json()
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
    if not admin_limiter.allow(f"admin|{ip}"):
        return render_template(
            "admin/login.html",
            username=username,
            prefill_password="",
            error="尝试次数太多，请稍后再试",
        ), 429
    cfg = _cfg()
    prefill = cfg.admin_password == "admin123"
    if username == cfg.admin_user and hmac.compare_digest(cfg.admin_password, password):
        session.clear()
        session["admin"] = True
        session["csrf"] = secrets.token_urlsafe(16)
        logging.getLogger("admin").info("admin login from %s", ip)
        return redirect(url_for("admin.dashboard"))
    logging.getLogger("admin").warning("admin login failed from %s", ip)
    return render_template(
        "admin/login.html",
        username=username,
        prefill_password="",
        error="用户名或密码不正确",
    ), 401


@admin_bp.route("/logout/", methods=["POST"])
def admin_logout():
    session.clear()
    return redirect(url_for("admin.admin_login"))


@admin_bp.route("/")
@admin_required
def dashboard():
    cfg = _cfg()
    return render_template(
        "admin/dashboard.html",
        csrf=session.get("csrf", ""),
        admin_user=cfg.admin_user,
    )


# ------------------------------------------------------------------ overview
@admin_bp.route("/api/overview")
@admin_required
def api_overview():
    store = _store()
    battle = _battle()
    stats = battle.stats()
    pending = sum(1 for a in store.appeals if a["status"] == "pending")
    today = time.strftime("%Y-%m-%d")
    battles_today = sum(
        1 for b in store.battles if time.strftime("%Y-%m-%d", time.localtime(b["created_at"])) == today
    )
    return jsonify(
        ok=True,
        data={
            "students": stats["students"],
            "online": stats["online"],
            "questions": len(store.questions),
            "rooms": stats["rooms"],
            "active_rooms": stats["active_rooms"],
            "pending_appeals": pending,
            "reports": len(store.reports),
            "battles_today": battles_today,
            "waiting": stats["waiting"],
            "in_battle": stats["in_battle"],
        },
    )


# ------------------------------------------------------------------ battles
@admin_bp.route("/api/battles")
@admin_required
def api_battles():
    store = _store()
    live = []
    for room in _battle().registry.all():
        if room.ended:
            continue
        live.append(
            {
                "code": room.code,
                "mode": room.mode,
                "phase": room.phase,
                "q_index": room.q_index,
                "total": len(room.questions),
                "players": [
                    {
                        "no": p.no,
                        "name": p.name,
                        "class": p.klass,
                        "score": p.score,
                        "connected": p.connected,
                        "is_ai": p.is_ai,
                    }
                    for p in room.players.values()
                ],
            }
        )
    return jsonify(ok=True, data={"live": live, "recent": store.recent_battles(60)})


# ------------------------------------------------------------------ questions
@admin_bp.route("/api/questions")
@admin_required
def api_questions():
    q = request.args.get("q", "").strip()
    store = _store()
    items = store.search_questions(q)
    return jsonify(
        ok=True,
        data={
            "questions": [i.to_dict() for i in items],
            "total": len(store.questions),
            "statuses": ["active", "appealing", "disabled"],
        },
    )


@admin_bp.route("/api/questions", methods=["POST"])
@admin_required
@csrf_required
def api_question_save():
    store = _store()
    data = _json()
    try:
        options = data.get("options") or []
        if isinstance(options, str):
            options = [x.strip() for x in options.splitlines() if x.strip()]
        if len(options) != 4:
            raise ValueError("选项必须是 4 行（每行一个选项）")
        payload = {
            "stem": str(data.get("stem", "")).strip(),
            "options": [str(x).strip() for x in options],
            "answer": int(data.get("answer", 0)),
            "explanation": str(data.get("explanation", "")).strip(),
            "tag": str(data.get("tag", "")).strip(),
            "source": str(data.get("source", "")).strip(),
            "status": str(data.get("status", "active")).strip() or "active",
        }
        if not payload["stem"]:
            raise ValueError("题干不能为空")
        if payload["status"] not in ("active", "appealing", "disabled"):
            raise ValueError("题目状态不合法")
        qid = data.get("id")
        if qid:
            q = store.update_question(int(qid), payload)
        else:
            q = store.insert_question(payload)
        return jsonify(ok=True, data=q.to_dict())
    except (ValueError, TypeError) as exc:
        return jsonify(ok=False, message=str(exc)), 400


@admin_bp.route("/api/questions/import", methods=["POST"])
@admin_required
@csrf_required
def api_question_import():
    store = _store()
    text = str(_json().get("text", ""))
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    ok, skipped = store.import_questions(lines)
    return jsonify(ok=True, data={"imported": ok, "skipped": skipped, "total": len(lines)})


@admin_bp.route("/api/questions/<int:qid>", methods=["DELETE"])
@admin_required
@csrf_required
def api_question_delete(qid: int):
    _store().delete_question(qid)
    return jsonify(ok=True)


# ------------------------------------------------------------------ students
@admin_bp.route("/api/students")
@admin_required
def api_students():
    q = request.args.get("q", "").strip()
    return jsonify(ok=True, data={"students": _store().list_students(q)})


@admin_bp.route("/api/students", methods=["POST"])
@admin_required
@csrf_required
def api_student_create():
    store = _store()
    data = _json()
    no = str(data.get("no", "")).strip()
    name = str(data.get("name", "")).strip()
    klass = str(data.get("class", "")).strip()
    stars = int(data.get("stars", 0) or 0)
    if not no.isdigit():
        return jsonify(ok=False, message="学号必须是纯数字"), 400
    if not name:
        return jsonify(ok=False, message="姓名不能为空"), 400
    try:
        s = store.create_student(
            no=no,
            name=name,
            klass=klass,
            pwd_hash=hash_password("123456"),
            must_change=True,
            stars=stars,
        )
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    return jsonify(ok=True, data=store.student_admin(s))


@admin_bp.route("/api/students/<no>", methods=["POST"])
@admin_required
@csrf_required
def api_student_update(no: str):
    store = _store()
    data = _json()
    try:
        store.update_student(
            no,
            name=str(data.get("name", "")).strip(),
            klass=str(data.get("class", "")).strip(),
            stars=int(data.get("stars", 0) or 0),
        )
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    s = store.get_student(no)
    return jsonify(ok=True, data=store.student_admin(s) if s else None)


@admin_bp.route("/api/students/<no>/reset", methods=["POST"])
@admin_required
@csrf_required
def api_student_reset(no: str):
    try:
        _store().reset_password(no)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 404
    return jsonify(ok=True, message="密码已重置为 123456")


@admin_bp.route("/api/students/<no>", methods=["DELETE"])
@admin_required
@csrf_required
def api_student_delete(no: str):
    _store().delete_student(no)
    return jsonify(ok=True)


# ------------------------------------------------------------------ appeals
@admin_bp.route("/api/appeals")
@admin_required
def api_appeals():
    store = _store()
    out = []
    for a in store.appeals:
        q = store.questions.get(a["question_id"])
        out.append(
            {
                **a,
                "stem": q.stem if q else "（题目已删除）",
                "answer": q.options[q.answer] if q else "",
            }
        )
    return jsonify(ok=True, data={"appeals": out})


@admin_bp.route("/api/appeals/<int:aid>", methods=["POST"])
@admin_required
@csrf_required
def api_appeal_resolve(aid: int):
    data = _json()
    action = str(data.get("action", ""))
    if action not in ("approve", "reject"):
        return jsonify(ok=False, message="操作不合法"), 400
    try:
        item = _store().resolve_appeal(aid, action == "approve")
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    return jsonify(ok=True, data=item)


# ------------------------------------------------------------------ AI logs
@admin_bp.route("/api/ai-logs")
@admin_required
def api_ai_logs():
    return jsonify(ok=True, data={"logs": list(_store().ai_logs)[:200]})


# ------------------------------------------------------------------ reports
@admin_bp.route("/api/reports")
@admin_required
def api_reports():
    return jsonify(ok=True, data={"reports": list(_store().reports)})


@admin_bp.route("/api/reports", methods=["POST"])
@admin_required
@csrf_required
def api_report_create():
    text = str(_json().get("text", "")).strip()
    try:
        item = _store().add_report(text, "manual")
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    socketio.emit("war_report", {"manual": True, "text": item["text"], "at": item["created_at"]})
    return jsonify(ok=True, data=item)


@admin_bp.route("/api/reports/<int:rid>", methods=["DELETE"])
@admin_required
@csrf_required
def api_report_delete(rid: int):
    _store().delete_report(rid)
    return jsonify(ok=True)


# ------------------------------------------------------------------ settings
@admin_bp.route("/api/settings")
@admin_required
def api_settings():
    return jsonify(ok=True, data=_store().get_settings())


@admin_bp.route("/api/settings", methods=["POST"])
@admin_required
@csrf_required
def api_settings_save():
    try:
        settings = _store().update_settings(_json())
    except Exception as exc:  # noqa: BLE001
        return jsonify(ok=False, message=f"保存失败：{exc}"), 400
    socketio.emit("settings_changed", settings)
    return jsonify(ok=True, data=settings)


# ------------------------------------------------------------------ health
@admin_bp.route("/api/health")
@admin_required
def api_admin_health():
    stats = _battle().stats()
    stats.update({"ok": True, "server_time": time.time()})
    return jsonify(stats)


__all__ = ["admin_bp"]
