"""Student-facing pages and HTTP API."""
from __future__ import annotations

import threading
import time
from functools import wraps
from typing import Any, Callable

from flask import (
    Blueprint,
    current_app,
    g,
    jsonify,
    render_template,
    request,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app import ai
from app.store import Student

main_bp = Blueprint(
    "main",
    __name__,
    static_folder="static",
    static_url_path="static",
)


class RateLimiter:
    def __init__(self, limit: int = 20, window: int = 60) -> None:
        self.limit = limit
        self.window = window
        self.buckets: dict[str, list[float]] = {}
        self.lock = threading.RLock()

    def reset(self, limit: int, window: int = 60) -> None:
        with self.lock:
            self.limit = limit
            self.window = window
            self.buckets.clear()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self.lock:
            bucket = self.buckets.setdefault(key, [])
            cutoff = now - self.window
            bucket[:] = [t for t in bucket if t > cutoff]
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            if len(self.buckets) > 5000:
                # prune empty/stale buckets to bound memory
                for k in list(self.buckets):
                    if not self.buckets[k]:
                        self.buckets.pop(k, None)
            return True


login_limiter = RateLimiter(20, 60)
api_limiter = RateLimiter(180, 60)
ai_limiter = RateLimiter(10, 60)


# ------------------------------------------------------------------ auth helpers
def _config():
    return current_app.extensions["config"]


def _store():
    return current_app.extensions["store"]


def _battle():
    return current_app.extensions["battle"]


def _serializer() -> URLSafeTimedSerializer:
    cfg = _config()
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="student-token")


def issue_token(student: Student) -> str:
    return _serializer().dumps({"no": student.no, "v": student.token_ver})


def verify_token(token: str) -> Student | None:
    if not token:
        return None
    cfg = _config()
    try:
        data = _serializer().loads(token, max_age=cfg.session_hours * 3600)
    except (BadSignature, SignatureExpired, Exception):
        return None
    student = _store().get_student(str(data.get("no", "")))
    if not student or int(data.get("v", -1)) != student.token_ver:
        return None
    return student


def _token_from_request() -> str:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return (request.args.get("token") or "").strip()


def current_student() -> Student | None:
    student = verify_token(_token_from_request())
    if student is None:
        # WebView/localStorage fallback: an HTTP-only cookie set at login
        student = verify_token(request.cookies.get("hz_token", ""))
    return student


def _set_auth_cookie(resp, token: str, remember: bool = True):
    """Set both an HTTP-only cookie (HTTP/API) and a JS-readable cookie.

    The JS-readable token is needed by Socket.IO when Android WebView has DOM
    storage disabled: the client cannot read an HTTP-only cookie, but can read
    document.cookie and send the token in the auth payload.
    """
    cfg = _config()
    max_age = cfg.session_hours * 3600 if remember else None
    resp.set_cookie(
        "hz_token", token, max_age=max_age, httponly=True,
        samesite="Lax", secure=False, path=cfg.base_path,
    )
    resp.set_cookie(
        "hz_token_js", token, max_age=max_age, httponly=False,
        samesite="Lax", secure=False, path=cfg.base_path,
    )
    return resp


def student_required(fn: Callable) -> Callable:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        student = current_student()
        if not student:
            return jsonify(ok=False, message="登录已失效，请重新登录"), 401
        g.student = student
        return fn(student, *args, **kwargs)

    return wrapper


def _json() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return request.form.to_dict() or {}


# ------------------------------------------------------------------ pages
@main_bp.route("/")
def index():
    return render_template("login.html")


@main_bp.route("/lobby/")
def lobby():
    return render_template("lobby.html")


@main_bp.route("/room/")
def room():
    return render_template("battle.html")


# ------------------------------------------------------------------ auth API
@main_bp.route("/api/login", methods=["POST"])
def api_login():
    data = _json()
    no = str(data.get("no", "")).strip()
    password = str(data.get("password", ""))
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
    if not login_limiter.allow(f"{no}|{ip}"):
        return jsonify(ok=False, message="尝试次数太多，请一分钟后重试"), 429
    store = _store()
    student, err = store.authenticate(no, password)
    if not student:
        return jsonify(ok=False, message=err or "学号或密码不正确"), 401
    token = issue_token(student)
    resp = jsonify(
        ok=True,
        token=token,
        must_change=student.must_change,
        student=store.public_student(student),
    )
    _set_auth_cookie(resp, token, bool(data.get("remember", True)))
    return resp


@main_bp.route("/api/password", methods=["POST"])
@student_required
def api_password(student: Student):
    data = _json()
    new_password = str(data.get("new_password", "") or data.get("password", ""))
    ok, message = _store().change_password(student, new_password)
    if not ok:
        return jsonify(ok=False, message=message), 400
    new_token = issue_token(student)
    resp = jsonify(ok=True, message=message, token=new_token)
    _set_auth_cookie(resp, new_token, bool(data.get("remember", True)))
    return resp


@main_bp.route("/api/logout", methods=["POST"])
@student_required
def api_logout(student: Student):
    student.token_ver += 1
    _store().db.execute(
        "UPDATE students SET token_ver=? WHERE student_no=?",
        (student.token_ver, student.no),
    )
    resp = jsonify(ok=True)
    resp.delete_cookie("hz_token", path=_config().base_path)
    resp.delete_cookie("hz_token_js", path=_config().base_path)
    return resp


@main_bp.route("/api/state", methods=["GET"])
@student_required
def api_state(student: Student):
    battle = _battle()
    return jsonify(
        _store().state(
            student,
            waiting=battle.waiting_list(),
            active_room=battle.active_room_for(student),
            paused_room=battle.paused_room_for(student),
        )
    )


@main_bp.route("/api/health", methods=["GET"])
def api_health():
    battle = _battle()
    cfg = _config()
    health = battle.stats()
    health.update(
        {
            "ok": True,
            "version": "1.0.0",
            "server_time": time.time(),
            "base_path": cfg.base_path,
            "socket_path": "/" + cfg.socket_path.lstrip("/"),
            "max_connections": cfg.max_connections,
        }
    )
    return jsonify(health)


# ------------------------------------------------------------------ student API
@main_bp.route("/api/appeal", methods=["POST"])
@student_required
def api_appeal(student: Student):
    data = _json()
    try:
        qid = int(data.get("question_id"))
    except (TypeError, ValueError):
        return jsonify(ok=False, message="题目不存在"), 400
    reason = str(data.get("reason", ""))[:300]
    try:
        item = _store().submit_appeal(student, qid, reason)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    return jsonify(ok=True, appeal=item)


@main_bp.route("/api/ask_ai", methods=["POST"])
@student_required
def api_ask_ai(student: Student):
    if not ai_limiter.allow(student.no):
        return jsonify(ok=False, message="问得太快了，休息一下再问"), 429
    data = _json()
    try:
        qid = int(data.get("question_id"))
    except (TypeError, ValueError):
        return jsonify(ok=False, message="题目不存在"), 400
    question = _store().questions.get(qid)
    if not question:
        return jsonify(ok=False, message="题目不存在"), 400
    text = str(data.get("text", ""))[:200]
    if not text.strip():
        return jsonify(ok=False, message="先写下你的疑问吧"), 400
    reply = ai.explain(question, text)
    try:
        result = _store().ai_ask(student, question, text, reply)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 429
    return jsonify(ok=True, answer=result["answer"], remaining=result["remaining"])


@main_bp.route("/api/leave", methods=["POST"])
@student_required
def api_leave(student: Student):
    battle = _battle()
    battle.mm.remove(student.no)
    if student.room_code:
        room = battle.registry.get(student.room_code)
        if room and not room.ended:
            # Page is going away: start the reconnect grace period rather than
            # immediately forfeiting an accidental refresh.
            battle.detach(student.sid or "", student.no)
        else:
            student.room_code = None
    return jsonify(ok=True)

@main_bp.route("/api/backpack", methods=["GET"])
@student_required
def api_backpack(student: Student):
    store = _store()
    items = []
    for qid, rec in sorted(student.wrong.items(), key=lambda kv: -kv[1].updated_at):
        if rec.mastered:
            continue
        q = store.questions.get(qid)
        if not q:
            continue
        items.append(
            {
                "id": q.id,
                "stem": q.stem,
                "options": q.options,
                "answer": q.answer,
                "answer_text": q.options[q.answer],
                "explanation": q.explanation,
                "tag": q.tag,
                "source": q.source,
                "status": q.status,
                "wrong_count": rec.wrong_count,
                "streak": rec.streak,
                "mastered": rec.mastered,
                "last_choice": rec.last_choice,
                "last_choice_text": q.options[rec.last_choice] if 0 <= rec.last_choice < 4 else "",
            }
        )
    return jsonify(
        ok=True,
        data={
            "items": items[:50],
            "total": len(items),
            "unmastered": store.unmastered_count(student),
            "coefficient": store.coefficient(student),
            "scores": {
                "training": student.training_score,
                "battle": student.battle_score,
                "elimination": student.elimination_score,
                "total": store.total_score(student),
            },
        },
    )
