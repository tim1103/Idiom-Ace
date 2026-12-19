"""Application factory."""
from __future__ import annotations

import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

from flask import Flask, g, jsonify, request

from app.battle import BattleService
from app.config import Config
from app.db import Database
from app.extensions import socketio
from app.routes import login_limiter, main_bp
from app.admin import admin_bp
from app.seed import ensure_demo_students, ensure_question_bank
from app.store import Store, hash_password
from app import sockets  # noqa: F401  (registers Socket.IO handlers)


def _configure_logging(level: str) -> None:
    root = logging.getLogger()
    if root.handlers:
        root.setLevel(level)
        return
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        os.makedirs("logs", exist_ok=True)
        handler = RotatingFileHandler(
            "logs/battle.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(handler)
    except OSError:
        pass


def create_app(config: Config | None = None) -> Flask:
    config = config or Config.load()
    _configure_logging(config.log_level)

    app = Flask(__name__, template_folder="templates", static_folder=None)
    app.config.update(
        SECRET_KEY=config.secret_key,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=max(1_048_576, config.max_message_bytes),
        JSON_SORT_KEYS=False,
    )
    app.json.ensure_ascii = False
    app.url_map.strict_slashes = False
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 3600

    app.extensions["config"] = config
    db = Database(config.db_path)
    app.extensions["db"] = db

    store = Store(config, db)
    app.extensions["store"] = store

    ensure_question_bank(store)
    if config.seed_demo:
        ensure_demo_students(store, hash_password)

    @app.context_processor
    def _inject_globals() -> dict[str, str]:
        return {"base_path": config.base_path, "app_name": "词林奇才"}

    battle = BattleService(store, config, socketio)
    app.extensions["battle"] = battle

    app.register_blueprint(main_bp, url_prefix=config.base_path)
    app.register_blueprint(admin_bp, url_prefix=config.base_path + "admin/")

    login_limiter.reset(config.login_rate_per_min)

    # ---------------- Socket.IO ----------------
    sio_kwargs: dict = {
        "path": config.socket_path,
        "async_mode": "threading" if sys.platform == "win32" else "gevent",
        "max_http_buffer_size": config.max_message_bytes,
        "ping_interval": 25,
        "ping_timeout": 20,
        "logger": False,
        "engineio_logger": False,
        "manage_session": False,
    }
    # Same-origin by default.  Only allow cross-origin Socket.IO when the
    # deployment explicitly sets CORS_ALLOWED_ORIGINS.
    if config.cors_origins:
        sio_kwargs["cors_allowed_origins"] = config.cors_origins
    socketio.init_app(app, **sio_kwargs)

    # ---------------- request timing / slow request log ----------------
    @app.before_request
    def _start_timer() -> None:
        g._start_time = time.perf_counter()

    @app.after_request
    def _log_slow(response):  # type: ignore[no-untyped-def]
        start = getattr(g, "_start_time", None)
        if start is not None:
            elapsed_ms = (time.perf_counter() - start) * 1000
            if elapsed_ms > config.slow_request_ms:
                logging.getLogger("http").warning(
                    "slow request %s %s %.1fms", request.method, request.path, elapsed_ms
                )
        if request.path.startswith(config.base_path + "api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # ---------------- error handlers ----------------
    @app.errorhandler(404)
    def _404(error):  # type: ignore[no-untyped-def]
        if request.path.startswith(config.base_path + "api/") or request.path.startswith(
            config.base_path + "admin/api/"
        ):
            return jsonify(ok=False, message="接口不存在"), 404
        return (
            jsonify(ok=False, message="页面不存在"),
            404,
        )

    @app.errorhandler(429)
    def _429(error):  # type: ignore[no-untyped-def]
        return jsonify(ok=False, message="操作太频繁，请稍等一下"), 429

    @app.errorhandler(500)
    def _500(error):  # type: ignore[no-untyped-def]
        logging.getLogger("http").exception("unhandled error on %s", request.path)
        return jsonify(ok=False, message="服务器出错了，请稍后重试"), 500

    battle.start()

    logging.getLogger("app").info(
        "词林奇才对战启动: %s:%s base=%s ws=/%s db=%s",
        config.host,
        config.port,
        config.base_path,
        config.socket_path,
        config.db_path,
    )
    if config.admin_password == "admin123":
        logging.getLogger("app").warning("管理员密码仍是默认值 admin123，请在生产环境修改")
    if not os.environ.get("SECRET_KEY") and not os.environ.get("CONFIG_FILE"):
        logging.getLogger("app").warning(
            "未设置 SECRET_KEY，重启后学生登录令牌与管理员会话会失效"
        )
    return app


__all__ = ["create_app"]
