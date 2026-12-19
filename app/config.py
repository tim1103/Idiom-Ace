"""Application configuration.

All settings can come from (in increasing priority):
  1. built-in defaults
  2. an optional JSON config file (``CONFIG_FILE`` env var, or ``config.json`` next to the package)
  3. environment variables (HOST, PORT, BASE_PATH, ...)

``BASE_PATH`` is normalised to a leading + trailing slash, e.g. ``/battle/``.
"""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def normalize_base_path(raw: Any) -> str:
    """Return a base path like ``/battle/`` (or ``/`` for the root)."""
    if raw is None:
        return "/"
    s = str(raw).strip()
    if not s or s == "/":
        return "/"
    if not s.startswith("/"):
        s = "/" + s
    if not s.endswith("/"):
        s += "/"
    parts = [p for p in s.split("/") if p and p not in (".", "..")]
    if not parts:
        return "/"
    return "/" + "/".join(parts) + "/"


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "y")


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class Config:
    """Runtime configuration (immutable in practice)."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or {}
        self.host: str = str(data.get("host", "0.0.0.0"))
        self.port: int = _as_int(data.get("port"), 8792)
        self.base_path: str = normalize_base_path(data.get("base_path", "/battle/"))
        # Socket.IO endpoint lives under the base path, e.g. /battle/socket.io
        self.socket_path: str = (
            "socket.io" if self.base_path == "/" else self.base_path.lstrip("/") + "socket.io"
        )
        self.secret_key: str = str(
            data.get("secret_key") or secrets.token_urlsafe(32)
        )
        self.admin_user: str = str(data.get("admin_user", "admin"))
        self.admin_password: str = str(data.get("admin_password", "admin123"))

        self.db_path: str = str(data.get("db_path", str(ROOT / "data" / "battle.db")))
        self.question_time: int = max(5, _as_int(data.get("question_time"), 30))
        self.pk_questions: int = max(1, _as_int(data.get("pk_questions"), 6))
        self.training_questions: int = max(1, _as_int(data.get("training_questions"), 10))
        self.reconnect_grace: int = max(5, _as_int(data.get("reconnect_grace"), 45))
        self.sweep_interval: int = max(5, _as_int(data.get("sweep_interval"), 15))
        self.max_message_bytes: int = max(10_000, _as_int(data.get("max_message_bytes"), 200_000))
        self.slow_request_ms: int = max(50, _as_int(data.get("slow_request_ms"), 800))
        self.password_min_len: int = max(4, _as_int(data.get("password_min_len"), 6))
        self.max_connections: int = max(10, _as_int(data.get("max_connections"), 1500))
        self.log_level: str = str(data.get("log_level", "INFO")).upper()
        self.login_rate_per_min: int = max(1, _as_int(data.get("login_rate_per_min"), 20))
        self.answer_rate_ms: int = max(50, _as_int(data.get("answer_rate_ms"), 200))
        self.cors_origins: str = str(data.get("cors_allowed_origins", ""))
        self.session_hours: int = max(1, _as_int(data.get("session_hours"), 12))
        self.lobby_poll_seconds: int = max(2, _as_int(data.get("lobby_poll_seconds"), 8))
        self.match_timeout: int = max(5, _as_int(data.get("match_timeout"), 120))
        self.seed_demo: bool = _as_bool(data.get("seed_demo"), True)

    # ------------------------------------------------------------------ helpers
    @property
    def url_prefix(self) -> str:
        return self.base_path

    def safe_dict(self) -> dict[str, Any]:
        """Config for logs / health (secrets redacted)."""
        return {
            "host": self.host,
            "port": self.port,
            "base_path": self.base_path,
            "socket_path": "/" + self.socket_path.lstrip("/"),
            "db_path": self.db_path,
            "question_time": self.question_time,
            "pk_questions": self.pk_questions,
            "training_questions": self.training_questions,
            "reconnect_grace": self.reconnect_grace,
            "max_connections": self.max_connections,
            "secret_key_set": bool(os.environ.get("SECRET_KEY")),
            "admin_default_password": self.admin_password == "admin123",
        }

    @classmethod
    def load(cls) -> "Config":
        data: dict[str, Any] = {}

        # 1) optional JSON config file
        cfg_path = os.environ.get("CONFIG_FILE")
        if not cfg_path:
            candidate = ROOT / "config.json"
            if candidate.exists():
                cfg_path = str(candidate)
        if cfg_path and Path(cfg_path).exists():
            try:
                data.update(json.loads(Path(cfg_path).read_text("utf-8")))
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"无法读取配置文件 {cfg_path}: {exc}") from exc

        # 2) environment overrides (documented knobs)
        env_map = {
            "HOST": "host",
            "PORT": "port",
            "BASE_PATH": "base_path",
            "SECRET_KEY": "secret_key",
            "ADMIN_USER": "admin_user",
            "ADMIN_PASSWORD": "admin_password",
            "DB_PATH": "db_path",
            "QUESTION_TIME": "question_time",
            "PK_QUESTIONS": "pk_questions",
            "TRAINING_QUESTIONS": "training_questions",
            "RECONNECT_GRACE": "reconnect_grace",
            "SWEEP_INTERVAL": "sweep_interval",
            "MAX_MESSAGE_BYTES": "max_message_bytes",
            "SLOW_REQUEST_MS": "slow_request_ms",
            "PASSWORD_MIN_LEN": "password_min_len",
            "MAX_CONNECTIONS": "max_connections",
            "LOG_LEVEL": "log_level",
            "LOGIN_RATE_PER_MIN": "login_rate_per_min",
            "ANSWER_RATE_MS": "answer_rate_ms",
            "CORS_ALLOWED_ORIGINS": "cors_allowed_origins",
            "SESSION_HOURS": "session_hours",
            "LOBBY_POLL_SECONDS": "lobby_poll_seconds",
            "MATCH_TIMEOUT": "match_timeout",
            "SEED_DEMO": "seed_demo",
        }
        for env_name, key in env_map.items():
            if env_name in os.environ and os.environ[env_name] != "":
                data[key] = os.environ[env_name]
        return cls(data)


__all__ = ["Config", "normalize_base_path", "ROOT"]
