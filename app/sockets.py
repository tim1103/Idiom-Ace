"""Socket.IO event handlers (student realtime channel)."""
from __future__ import annotations

import logging
import time
from typing import Any

from flask import current_app, request

from app.extensions import socketio
from app.routes import verify_token

logger = logging.getLogger("socket")


def _battle():
    return current_app.extensions["battle"]


def _store():
    return current_app.extensions["store"]


def _student() -> Any:
    battle = _battle()
    no = battle.sid_student.get(request.sid)
    if not no:
        return None
    return _store().get_student(no)


def _err(message: str) -> None:
    socketio.emit("app_error", {"message": message}, to=request.sid)


@socketio.on("connect")
def on_connect() -> None:
    battle = _battle()
    battle.connections += 1
    if battle.connections > battle.cfg.max_connections:
        logger.warning("connection limit reached (%s), rejecting %s", battle.connections, request.sid)
        socketio.emit("app_error", {"message": "当前在线人数太多，请稍后再试"}, to=request.sid)
        try:
            socketio.server.disconnect(request.sid)
        except Exception:
            pass
        return
    logger.debug("socket connect %s", request.sid)


@socketio.on("disconnect")
def on_disconnect() -> None:
    battle = _battle()
    battle.connections = max(0, battle.connections - 1)
    no = battle.sid_student.pop(request.sid, None)
    if no:
        battle.detach(request.sid, no)
    logger.debug("socket disconnect %s (%s)", request.sid, no)


@socketio.on("auth")
def on_auth(data: dict[str, Any] | None = None) -> None:
    data = data or {}
    student = verify_token(str(data.get("token", "")))
    if not student:
        student = verify_token(request.cookies.get("hz_token", ""))
    if not student:
        socketio.emit("auth_error", {"message": "登录已失效，请重新登录"}, to=request.sid)
        try:
            socketio.server.disconnect(request.sid)
        except Exception:
            pass
        return
    if student.must_change:
        socketio.emit(
            "auth_error",
            {"message": "首次登录请先设置新密码，再进入战场"},
            to=request.sid,
        )
        try:
            socketio.server.disconnect(request.sid)
        except Exception:
            pass
        return
    battle = _battle()
    old_sid = student.sid
    battle.attach(student, request.sid)
    battle.sid_student[request.sid] = student.no
    if old_sid and old_sid != request.sid:
        try:
            socketio.emit(
                "session_replaced",
                {"message": "该账号已在其他页面/设备登录"},
                to=old_sid,
            )
            socketio.server.disconnect(old_sid)
        except Exception:
            pass
    state = _store().state(
        student,
        waiting=battle.waiting_list(),
        active_room=battle.active_room_for(student),
        paused_room=battle.paused_room_for(student),
    )
    socketio.emit(
        "welcome",
        {
            "ok": True,
            "student": _store().public_student(student),
            "active_room": battle.active_room_for(student),
            "state": state,
        },
        to=request.sid,
    )
    logger.debug("auth ok no=%s sid=%s", student.no, request.sid)


@socketio.on("find_match")
def on_find_match(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    mode = str((data or {}).get("mode", "random"))
    ok, message = _battle().find_match(student, mode)
    if not ok:
        _err(message)


@socketio.on("start_training")
def on_start_training(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    ok, message = _battle().start_training(student)
    if not ok:
        _err(message)


@socketio.on("start_revival")
def on_start_revival(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    ok, message = _battle().start_revival(student)
    if not ok:
        _err(message)


@socketio.on("enter_room")
def on_enter_room(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    code = str((data or {}).get("code", ""))
    _battle().enter_room(student, code, request.sid)


@socketio.on("answer")
def on_answer(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    data = data or {}
    ok, message = _battle().submit_answer(
        student,
        str(data.get("code", "")),
        data.get("q", -1),
        data.get("choice", -1),
        str(data.get("nonce", "")),
    )
    if not ok:
        socketio.emit(
            "answer_ack", {"ok": False, "message": message}, to=request.sid
        )


@socketio.on("leave_to_lobby")
def on_leave_to_lobby(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    code = str((data or {}).get("code", ""))
    ok, message = _battle().leave_to_lobby(student, code)
    if not ok:
        _err(message)


@socketio.on("leave_room")
def on_leave_room(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    code = str((data or {}).get("code", ""))
    ok, message = _battle().leave_room(student, code)
    if not ok:
        _err(message)


@socketio.on("rematch_vote")
def on_rematch(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    code = str((data or {}).get("code", ""))
    ok, message = _battle().rematch(student, code)
    if not ok:
        _err(message)


@socketio.on("sync")
def on_sync(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return
    battle = _battle()
    code = str((data or {}).get("code", "")) or student.room_code or ""
    room = battle.registry.get(code) if code else None
    if not room or student.no not in room.players:
        socketio.emit("app_error", {"message": "房间不存在"}, to=request.sid)
        return
    socketio.emit("room_state", battle.snapshot(room, student.no), to=request.sid)


@socketio.on("challenge")
def on_challenge(data: dict[str, Any] | None = None) -> None:
    student = _student()
    if not student:
        return _err("请先登录")
    ok, message = _battle().challenge(student, str((data or {}).get("target_no", "")))
    if not ok:
        _err(message)


@socketio.on("cancel_match")
def on_cancel_match() -> None:
    student = _student()
    if student:
        _battle().mm.remove(student.no)


@socketio.on("ping")
def on_ping() -> None:
    socketio.emit("pong", {"server_now": time.time(), "t": time.time()}, to=request.sid)
