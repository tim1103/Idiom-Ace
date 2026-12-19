"""In-memory authoritative state backed by SQLite.

Everything the hot path needs lives here.  SQLite is only touched at startup
and by a batched flusher, so request handlers never wait on disk.
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable

from werkzeug.security import check_password_hash, generate_password_hash

from app.config import Config
from app.db import Database
from app.seed import DEFAULT_SETTINGS, QUESTION_BANK

try:  # gevent is patched in the server; plain scripts also work
    from gevent import lock as _gevent_lock  # type: ignore

    RLock = _gevent_lock.RLock  # type: ignore[misc,assignment]
except Exception:  # pragma: no cover
    RLock = threading.RLock  # type: ignore[misc,assignment]


# --------------------------------------------------------------------------- data
@dataclass
class Question:
    id: int
    stem: str
    options: list[str]
    answer: int
    explanation: str
    tag: str
    source: str
    status: str = "active"
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "stem": self.stem,
            "options": self.options,
            "answer": self.answer,
            "explanation": self.explanation,
            "tag": self.tag,
            "source": self.source,
            "status": self.status,
        }


@dataclass
class WrongRecord:
    question_id: int
    wrong_count: int = 0
    streak: int = 0
    mastered: bool = False
    last_choice: int = -1
    updated_at: float = 0.0


@dataclass
class Student:
    id: int
    no: str
    name: str
    klass: str
    pwd_hash: str
    must_change: bool
    battle_score: int = 0
    training_score: int = 0
    elimination_score: int = 0
    games: int = 0
    wins: int = 0
    losses: int = 0
    training_sessions: int = 0
    stars: int = 0
    token_ver: int = 0
    created_at: float = 0.0

    # runtime only
    mastered: set[int] = field(default_factory=set)
    wrong: dict[int, WrongRecord] = field(default_factory=dict)
    online: bool = False
    sid: str | None = None
    room_code: str | None = None
    in_battle: bool = False
    last_seen: float = 0.0
    today: str = ""
    today_wins: int = 0
    today_losses: int = 0
    challenge_count: int = 0
    challenge_day: str = ""
    last_answer_ms: int = 0

    def ensure_day(self) -> None:
        today = date.today().isoformat()
        if self.today != today:
            self.today = today
            self.today_wins = 0
            self.today_losses = 0
        if self.challenge_day != today:
            self.challenge_day = today
            self.challenge_count = 0


# --------------------------------------------------------------------------- utils
def _coef(base: int) -> int:
    if base <= 500:
        return 1
    if base <= 1000:
        return 2
    return 3


def parse_dt(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value or value == "0":
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "y")


def hash_password(password: str) -> str:
    # 20k iterations is ~8-15ms: fine for a classroom login burst, not brute-force friendly.
    return generate_password_hash(password, method="pbkdf2:sha256:20000")


def verify_password(password: str, pwd_hash: str) -> bool:
    try:
        return check_password_hash(pwd_hash, password)
    except Exception:
        return False


def valid_password(password: str, min_len: int) -> bool:
    return bool(password) and password.isdigit() and len(password) >= min_len


# --------------------------------------------------------------------------- store
class Store:
    def __init__(self, cfg: Config, db: Database) -> None:
        self.cfg = cfg
        self.db = db
        self._lock = RLock()
        self._cache_lock = RLock()

        self.students: dict[str, Student] = {}
        self.questions: dict[int, Question] = {}
        self.settings: dict[str, str] = dict(DEFAULT_SETTINGS)

        self.reports: deque[dict[str, Any]] = deque(maxlen=50)
        self.appeals: deque[dict[str, Any]] = deque(maxlen=200)
        self.ai_logs: deque[dict[str, Any]] = deque(maxlen=200)
        self.battles: deque[dict[str, Any]] = deque(maxlen=200)

        self._dirty_stats: set[str] = set()
        self._dirty_wrong: set[tuple[str, int]] = set()
        self._dirty_mastered: set[tuple[str, int]] = set()
        self._dirty_lock = RLock()
        self._last_flush = 0.0
        self._started_at = time.time()

        self._ai_counts: dict[tuple[str, int], int] = {}
        self._ai_lock = RLock()

        self._lb_cache: tuple[float, list[dict], dict[str, int]] | None = None
        self._train_lb_cache: tuple[float, list[dict]] | None = None
        self._class_cache: tuple[float, list[dict]] | None = None

        self._load()

    # ------------------------------------------------------------------ loading
    def _load(self) -> None:
        rows = self.db.query("SELECT * FROM questions ORDER BY id")
        for r in rows:
            try:
                options = json.loads(r["options"])
            except ValueError:
                options = []
            if len(options) == 4 and 0 <= int(r["answer"]) < 4:
                self.questions[int(r["id"])] = Question(
                    id=int(r["id"]),
                    stem=r["stem"],
                    options=options,
                    answer=int(r["answer"]),
                    explanation=r["explanation"] or "",
                    tag=r["tag"] or "",
                    source=r["source"] or "",
                    status=r["status"] or "active",
                    created_at=float(r["created_at"] or 0),
                )

        for r in self.db.query("SELECT * FROM settings"):
            self.settings[r["key"]] = r["value"]

        for r in self.db.query("SELECT * FROM students ORDER BY id"):
            s = Student(
                id=int(r["id"]),
                no=r["student_no"],
                name=r["name"],
                klass=r["klass"] or "",
                pwd_hash=r["pwd_hash"],
                must_change=bool(r["must_change"]),
                battle_score=int(r["battle_score"] or 0),
                training_score=int(r["training_score"] or 0),
                elimination_score=int(r["elimination_score"] or 0),
                games=int(r["games"] or 0),
                wins=int(r["wins"] or 0),
                losses=int(r["losses"] or 0),
                training_sessions=int(r["training_sessions"] or 0),
                stars=int(r["stars"] or 0),
                token_ver=int(r["token_ver"] or 0),
                created_at=float(r["created_at"] or 0),
            )
            self.students[s.no] = s

        for r in self.db.query("SELECT * FROM wrong_answers"):
            s = self.students.get(r["student_no"])
            if not s:
                continue
            s.wrong[int(r["question_id"])] = WrongRecord(
                question_id=int(r["question_id"]),
                wrong_count=int(r["wrong_count"] or 0),
                streak=int(r["streak"] or 0),
                mastered=bool(r["mastered"]),
                last_choice=int(r["last_choice"]) if "last_choice" in r.keys() else -1,
                updated_at=float(r["updated_at"] or 0),
            )
        for r in self.db.query("SELECT student_no, question_id FROM mastered"):
            s = self.students.get(r["student_no"])
            if s:
                s.mastered.add(int(r["question_id"]))

        for r in self.db.query("SELECT * FROM reports ORDER BY id DESC LIMIT 50"):
            self.reports.appendleft(self._report_row(r))
        for r in self.db.query("SELECT * FROM appeals ORDER BY id DESC LIMIT 200"):
            self.appeals.append(self._appeal_row(r))
        for r in self.db.query("SELECT * FROM ai_logs ORDER BY id DESC LIMIT 200"):
            self.ai_logs.appendleft(self._ai_row(r))
        for r in self.db.query("SELECT * FROM battles ORDER BY id DESC LIMIT 200"):
            self.battles.append(self._battle_row(r))

    @staticmethod
    def _report_row(r: Any) -> dict[str, Any]:
        return {
            "id": int(r["id"]),
            "text": r["text"],
            "source": r["source"],
            "created_at": float(r["created_at"] or 0),
        }

    @staticmethod
    def _appeal_row(r: Any) -> dict[str, Any]:
        return {
            "id": int(r["id"]),
            "question_id": int(r["question_id"]),
            "student_no": r["student_no"],
            "student_name": r["student_name"],
            "reason": r["reason"],
            "status": r["status"],
            "created_at": float(r["created_at"] or 0),
            "resolved_at": float(r["resolved_at"]) if r["resolved_at"] else None,
        }

    @staticmethod
    def _ai_row(r: Any) -> dict[str, Any]:
        return {
            "id": int(r["id"]),
            "student_no": r["student_no"],
            "student_name": r["student_name"],
            "question_id": int(r["question_id"]) if r["question_id"] else None,
            "role": r["role"],
            "content": r["content"],
            "created_at": float(r["created_at"] or 0),
        }

    @staticmethod
    def _battle_row(r: Any) -> dict[str, Any]:
        try:
            players = json.loads(r["players"] or "[]")
        except ValueError:
            players = []
        try:
            scores = json.loads(r["scores"] or "{}")
        except ValueError:
            scores = {}
        return {
            "id": int(r["id"]),
            "code": r["code"],
            "mode": r["mode"],
            "players": players,
            "winner_no": r["winner_no"],
            "scores": scores,
            "result": r["result"] or "",
            "created_at": float(r["created_at"] or 0),
            "duration": float(r["duration"] or 0),
        }

    # ------------------------------------------------------------------ settings
    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            raw = dict(self.settings)
        classes = [c.strip() for c in raw.get("classes", "").split(",") if c.strip()]
        return {
            "activity_name": raw.get("activity_name", "知识对战"),
            "question_time": self._int(raw.get("question_time"), self.cfg.question_time),
            "battle_start": raw.get("battle_start", "0"),
            "battle_end": raw.get("battle_end", "0"),
            "classes": classes,
            "hard_after_sessions": self._int(raw.get("hard_after_sessions"), 20),
            "class_brawl": parse_bool(raw.get("class_brawl")),
            "maintenance": parse_bool(raw.get("maintenance")),
            "pk_questions": self._int(raw.get("pk_questions"), self.cfg.pk_questions),
            "training_questions": self._int(
                raw.get("training_questions"), self.cfg.training_questions
            ),
            "access_code": raw.get("access_code", ""),
        }

    @staticmethod
    def _int(value: Any, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = set(DEFAULT_SETTINGS.keys())
        clean: dict[str, str] = {}
        with self._lock:
            for key, value in updates.items():
                if key not in allowed:
                    continue
                clean[key] = "" if value is None else str(value).strip()
            # validation
            for k in ("question_time", "hard_after_sessions", "pk_questions", "training_questions"):
                if k in clean:
                    clean[k] = str(max(1, self._int(clean[k], 1)))
            if "battle_start" in clean:
                clean["battle_start"] = self._norm_dt(clean["battle_start"])
            if "battle_end" in clean:
                clean["battle_end"] = self._norm_dt(clean["battle_end"])
            self.settings.update(clean)
            rows = [(k, v) for k, v in clean.items()]
        if rows:
            self.db.executemany(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                rows,
            )
        self.invalidate_caches()
        return self.get_settings()

    @staticmethod
    def _norm_dt(value: str) -> str:
        value = (value or "").strip()
        if not value or value == "0":
            return "0"
        dt = parse_dt(value)
        return dt.strftime("%Y-%m-%d %H:%M") if dt else "0"

    # ------------------------------------------------------------------ battle window
    def window_status(self) -> dict[str, Any]:
        settings = self.get_settings()
        now = datetime.now()
        start = parse_dt(settings["battle_start"])
        end = parse_dt(settings["battle_end"])
        return {
            "maintenance": settings["maintenance"],
            "started": bool(start and now >= start) or not start,
            "ended": bool(end and now >= end),
            "open": (not start or now >= start) and (not end or now < end),
            "start_text": settings["battle_start"],
            "end_text": settings["battle_end"],
        }

    # ------------------------------------------------------------------ students
    def student_count(self) -> int:
        with self._lock:
            return len(self.students)

    def question_count(self) -> int:
        with self._lock:
            return len(self.questions)

    def get_student(self, no: str) -> Student | None:
        return self.students.get(no)

    def list_students(self, q: str = "") -> list[dict[str, Any]]:
        q = (q or "").strip().lower()
        with self._lock:
            students = list(self.students.values())
        out = []
        for s in students:
            if q and q not in s.no.lower() and q not in s.name.lower() and q not in s.klass.lower():
                continue
            out.append(self.student_admin(s))
        out.sort(key=lambda x: x["no"])
        return out

    def student_admin(self, s: Student) -> dict[str, Any]:
        return {
            "id": s.id,
            "no": s.no,
            "name": s.name,
            "class": s.klass,
            "must_change": s.must_change,
            "stars": s.stars,
            "battle_score": s.battle_score,
            "training_score": s.training_score,
            "elimination_score": s.elimination_score,
            "total": self.total_score(s),
            "games": s.games,
            "wins": s.wins,
            "losses": s.losses,
            "training_sessions": s.training_sessions,
            "online": s.online,
            "room": s.room_code,
        }

    def authenticate(self, no: str, password: str) -> tuple[Student | None, str]:
        no = (no or "").strip()
        if not no.isdigit():
            return None, "学号需要是纯数字"
        s = self.get_student(no)
        if s is None:
            return None, "学号或密码不正确"
        if not verify_password(password or "", s.pwd_hash):
            return None, "学号或密码不正确"
        s.ensure_day()
        return s, ""

    def create_student(
        self,
        *,
        no: str,
        name: str,
        klass: str,
        pwd_hash: str,
        must_change: bool,
        stars: int = 0,
    ) -> Student:
        now = time.time()
        with self._lock:
            if no in self.students:
                raise ValueError("该学号已存在")
            cur = self.db.execute(
                "INSERT INTO students(student_no,name,klass,pwd_hash,must_change,stars,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (no, name, klass, pwd_hash, 1 if must_change else 0, stars, now),
            )
            s = Student(
                id=cur,
                no=no,
                name=name,
                klass=klass,
                pwd_hash=pwd_hash,
                must_change=must_change,
                stars=stars,
                created_at=now,
            )
            self.students[no] = s
        self.invalidate_caches()
        return s

    def update_student(self, no: str, *, name: str, klass: str, stars: int | None = None) -> None:
        with self._lock:
            s = self.students.get(no)
            if not s:
                raise ValueError("学生不存在")
            s.name = name
            s.klass = klass
            if stars is not None:
                s.stars = max(0, int(stars))
            self.db.execute(
                "UPDATE students SET name=?, klass=?, stars=? WHERE student_no=?",
                (s.name, s.klass, s.stars, no),
            )
        self.invalidate_caches()

    def reset_password(self, no: str) -> None:
        with self._lock:
            s = self.students.get(no)
            if not s:
                raise ValueError("学生不存在")
            s.pwd_hash = hash_password("123456")
            s.must_change = True
            s.token_ver += 1
            self.db.execute(
                "UPDATE students SET pwd_hash=?, must_change=1, token_ver=? WHERE student_no=?",
                (s.pwd_hash, s.token_ver, no),
            )

    def delete_student(self, no: str) -> None:
        with self._lock:
            s = self.students.pop(no, None)
            if not s:
                return
            self.db.execute("DELETE FROM students WHERE student_no=?", (no,))
            self.db.execute("DELETE FROM wrong_answers WHERE student_no=?", (no,))
            self.db.execute("DELETE FROM mastered WHERE student_no=?", (no,))
        self.invalidate_caches()

    def change_password(self, s: Student, new_password: str) -> tuple[bool, str]:
        if not valid_password(new_password, self.cfg.password_min_len):
            return False, f"新密码至少 {self.cfg.password_min_len} 位数字"
        if verify_password(new_password, s.pwd_hash):
            return False, "新密码不能和原密码相同"
        with self._lock:
            s.pwd_hash = hash_password(new_password)
            s.must_change = False
            s.token_ver += 1
            self.db.execute(
                "UPDATE students SET pwd_hash=?, must_change=0, token_ver=? WHERE student_no=?",
                (s.pwd_hash, s.token_ver, s.no),
            )
        return True, "密码已更新"

    def set_online(self, s: Student, sid: str | None) -> None:
        with self._lock:
            s.online = sid is not None
            s.sid = sid
            s.last_seen = time.time() if sid else s.last_seen

    def set_room(self, s: Student, code: str | None) -> None:
        with self._lock:
            s.room_code = code

    # ------------------------------------------------------------------ scores
    def coefficient(self, s: Student) -> int:
        return _coef(s.training_score + s.battle_score + s.elimination_score)

    def unmastered_count(self, s: Student) -> int:
        return sum(1 for w in s.wrong.values() if not w.mastered)

    def total_score(self, s: Student) -> int:
        return (
            s.training_score
            + s.battle_score
            - self.unmastered_count(s) * self.coefficient(s)
            + s.elimination_score
        )

    def record_wrong(self, s: Student, question_id: int, choice: int | None = None) -> None:
        with self._lock:
            s.ensure_day()
            rec = s.wrong.get(question_id)
            if rec is None:
                rec = WrongRecord(question_id=question_id)
                s.wrong[question_id] = rec
            rec.wrong_count += 1
            rec.streak = 0
            rec.mastered = False
            if choice is not None:
                rec.last_choice = int(choice)
            rec.updated_at = time.time()
            if question_id in s.mastered:
                s.mastered.discard(question_id)
            with self._dirty_lock:
                self._dirty_stats.add(s.no)
                self._dirty_wrong.add((s.no, question_id))
                self._dirty_mastered.add((s.no, question_id))
            self.invalidate_caches()

    def record_correct(self, s: Student, question_id: int, mode: str) -> dict[str, Any]:
        """Apply mastery rules. Returns {mastered: bool, points: int}."""
        gained = 0
        mastered = False
        with self._lock:
            s.ensure_day()
            rec = s.wrong.get(question_id)
            if rec is not None and not rec.mastered:
                rec.streak += 1
                rec.updated_at = time.time()
                if rec.streak >= 2:
                    rec.mastered = True
                    mastered = True
                    s.mastered.add(question_id)
                    if mode == "revival":
                        gained = 5 * self.coefficient(s)
                        s.elimination_score += gained
                    elif mode == "training":
                        gained = 5
                        s.training_score += gained
                    # PK: mastery clears the penalty but awards no extra points
                with self._dirty_lock:
                    self._dirty_wrong.add((s.no, question_id))
                    self._dirty_mastered.add((s.no, question_id))
                    self._dirty_stats.add(s.no)
            elif question_id not in s.mastered:
                # brand-new question mastered on first correct answer
                if mode in ("training", "revival"):
                    s.mastered.add(question_id)
                    gained = 5
                    s.training_score += gained
                    mastered = True
                    with self._dirty_lock:
                        self._dirty_mastered.add((s.no, question_id))
                        self._dirty_stats.add(s.no)
            self.invalidate_caches()
        return {"mastered": mastered, "points": gained}

    def apply_battle_result(self, s: Student, delta: int, won: bool, draw: bool) -> None:
        s.ensure_day()
        with self._lock:
            s.battle_score += delta
            s.games += 1
            if draw:
                pass
            elif won:
                s.wins += 1
                s.today_wins += 1
            else:
                s.losses += 1
                s.today_losses += 1
            with self._dirty_lock:
                self._dirty_stats.add(s.no)
        self.invalidate_caches()

    def finish_training(self, s: Student) -> None:
        with self._lock:
            s.training_sessions += 1
            with self._dirty_lock:
                self._dirty_stats.add(s.no)
        self.invalidate_caches()

    def add_points_delta(self, s: Student, delta: int) -> None:
        """Adjust battle score for a PK question (persisted at battle end)."""
        with self._lock:
            s.battle_score += delta
            with self._dirty_lock:
                self._dirty_stats.add(s.no)
        self.invalidate_caches()

    # ------------------------------------------------------------------ leaderboard
    def invalidate_caches(self) -> None:
        with self._cache_lock:
            self._lb_cache = None
            self._train_lb_cache = None
            self._class_cache = None

    def leaderboard(self) -> tuple[list[dict[str, Any]], dict[str, int]]:
        with self._cache_lock:
            cache = self._lb_cache
        if cache and time.time() - cache[0] < 2.0:
            return cache[1], cache[2]
        with self._lock:
            students = list(self.students.values())
        ranked = sorted(students, key=lambda s: (-self.total_score(s), s.no))
        rank = {s.no: i + 1 for i, s in enumerate(ranked)}
        top = [self.public_student(s, rank.get(s.no)) for s in ranked[:5]]
        with self._cache_lock:
            self._lb_cache = (time.time(), top, rank)
        return top, rank

    def public_student(self, s: Student, rank: int | None = None) -> dict[str, Any]:
        if rank is None:
            _, ranks = self.leaderboard()
            rank = ranks.get(s.no)
        return {
            "no": s.no,
            "name": s.name,
            "class": s.klass,
            "total": self.total_score(s),
            "rank": rank,
            "stars": s.stars,
            "training": s.training_sessions,
            "training_score": s.training_score,
            "games": s.games,
            "wrong": self.unmastered_count(s),
            "coef": self.coefficient(s),
            "online": s.online,
            "today_wins": s.today_wins,
            "today_losses": s.today_losses,
            "must_change": s.must_change,
        }

    def training_leaderboard(self) -> list[dict[str, Any]]:
        with self._cache_lock:
            cache = self._train_lb_cache
        if cache and time.time() - cache[0] < 2.0:
            return cache[1]
        with self._lock:
            students = list(self.students.values())
        ranked = sorted(students, key=lambda s: (-s.training_score, s.no))[:5]
        top = [self.public_student(s) for s in ranked]
        with self._cache_lock:
            self._train_lb_cache = (time.time(), top)
        return top

    def class_stats(self) -> list[dict[str, Any]]:
        with self._cache_lock:
            cache = self._class_cache
        if cache and time.time() - cache[0] < 2.0:
            return cache[1]
        groups: dict[str, dict[str, Any]] = {}
        with self._lock:
            students = list(self.students.values())
        for s in students:
            g = groups.setdefault(
                s.klass or "未分班",
                {
                    "class": s.klass or "未分班",
                    "total": 0,
                    "online": 0,
                    "in_battle": 0,
                    "wins": 0,
                    "losses": 0,
                },
            )
            g["total"] += 1
            if s.online:
                g["online"] += 1
            if s.in_battle:
                g["in_battle"] += 1
            g["wins"] += s.today_wins
            g["losses"] += s.today_losses
        out = sorted(groups.values(), key=lambda x: x["class"])
        with self._cache_lock:
            self._class_cache = (time.time(), out)
        return out

    def waiting_summary(self, waiting: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        return list(waiting)

    # ------------------------------------------------------------------ questions
    def insert_question(self, data: dict[str, Any]) -> Question:
        options = list(data.get("options") or [])
        if len(options) != 4:
            raise ValueError("题目必须有 4 个选项")
        answer = int(data.get("answer", 0))
        if not 0 <= answer < 4:
            raise ValueError("正确答案序号必须是 0-3")
        now = time.time()
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO questions(stem,options,answer,explanation,tag,source,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    data["stem"].strip(),
                    json.dumps(options, ensure_ascii=False),
                    answer,
                    (data.get("explanation") or "").strip(),
                    (data.get("tag") or "").strip(),
                    (data.get("source") or "").strip(),
                    data.get("status", "active"),
                    now,
                ),
            )
            q = Question(
                id=cur,
                stem=data["stem"].strip(),
                options=options,
                answer=answer,
                explanation=(data.get("explanation") or "").strip(),
                tag=(data.get("tag") or "").strip(),
                source=(data.get("source") or "").strip(),
                status=data.get("status", "active"),
                created_at=now,
            )
            self.questions[q.id] = q
        return q

    def update_question(self, qid: int, data: dict[str, Any]) -> Question:
        with self._lock:
            q = self.questions.get(qid)
            if not q:
                raise ValueError("题目不存在")
            options = list(data.get("options", q.options))
            if len(options) != 4:
                raise ValueError("题目必须有 4 个选项")
            answer = int(data.get("answer", q.answer))
            if not 0 <= answer < 4:
                raise ValueError("正确答案序号必须是 0-3")
            q.stem = data.get("stem", q.stem).strip()
            q.options = options
            q.answer = answer
            q.explanation = (data.get("explanation") or "").strip()
            q.tag = (data.get("tag") or "").strip()
            q.source = (data.get("source") or "").strip()
            q.status = data.get("status", q.status)
            self.db.execute(
                "UPDATE questions SET stem=?,options=?,answer=?,explanation=?,tag=?,source=?,status=? "
                "WHERE id=?",
                (
                    q.stem,
                    json.dumps(q.options, ensure_ascii=False),
                    q.answer,
                    q.explanation,
                    q.tag,
                    q.source,
                    q.status,
                    qid,
                ),
            )
        return q

    def delete_question(self, qid: int) -> None:
        with self._lock:
            self.questions.pop(qid, None)
            for s in self.students.values():
                s.wrong.pop(qid, None)
                s.mastered.discard(qid)
            self.db.execute("DELETE FROM questions WHERE id=?", (qid,))
            self.db.execute("DELETE FROM wrong_answers WHERE question_id=?", (qid,))
            self.db.execute("DELETE FROM mastered WHERE question_id=?", (qid,))
        self.invalidate_caches()

    def search_questions(self, q: str = "") -> list[Question]:
        q = (q or "").strip().lower()
        with self._lock:
            items = list(self.questions.values())
        if q:
            items = [
                i
                for i in items
                if q in i.stem.lower() or q in i.tag.lower() or q in i.source.lower()
            ]
        items.sort(key=lambda x: -x.created_at)
        return items

    def active_questions(self) -> list[Question]:
        with self._lock:
            return [q for q in self.questions.values() if q.status == "active"]

    def import_questions(self, lines: list[str]) -> tuple[int, int]:
        """Bulk import: stem|opt1|opt2|opt3|opt4|answer(0-based)|explanation."""
        ok = 0
        skipped = 0
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 6:
                skipped += 1
                continue
            stem, *rest = parts
            if len(rest) < 3:
                skipped += 1
                continue
            options = rest[:4]
            try:
                answer = int(rest[4])
            except (ValueError, IndexError):
                skipped += 1
                continue
            if len(options) != 4 or not 0 <= answer < 4:
                skipped += 1
                continue
            explanation = rest[5] if len(rest) > 5 else ""
            try:
                self.insert_question(
                    {
                        "stem": stem,
                        "options": options,
                        "answer": answer,
                        "explanation": explanation,
                        "tag": "批量导入",
                        "source": "老师导入",
                    }
                )
                ok += 1
            except Exception:
                skipped += 1
        return ok, skipped

    # ------------------------------------------------------------------ reports
    def add_report(self, text: str, source: str = "manual") -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            raise ValueError("战报内容不能为空")
        now = time.time()
        rid = self.db.execute(
            "INSERT INTO reports(text,source,created_at) VALUES(?,?,?)", (text, source, now)
        )
        item = {"id": rid, "text": text, "source": source, "created_at": now}
        with self._lock:
            self.reports.appendleft(item)
        return item

    def delete_report(self, rid: int) -> None:
        with self._lock:
            before = len(self.reports)
            self.reports = deque([r for r in self.reports if r["id"] != rid], maxlen=50)
            if len(self.reports) == before:
                return
        self.db.execute("DELETE FROM reports WHERE id=?", (rid,))

    # ------------------------------------------------------------------ appeals
    def submit_appeal(self, s: Student, question_id: int, reason: str) -> dict[str, Any]:
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("请写一下申诉理由")
        with self._lock:
            q = self.questions.get(question_id)
            if not q:
                raise ValueError("题目不存在")
            for a in self.appeals:
                if a["question_id"] == question_id and a["student_no"] == s.no and a["status"] == "pending":
                    raise ValueError("这题你已经申诉过了，等老师处理")
            now = time.time()
            aid = self.db.execute(
                "INSERT INTO appeals(question_id,student_no,student_name,reason,status,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (question_id, s.no, s.name, reason, "pending", now),
            )
            q.status = "appealing"
            self.db.execute("UPDATE questions SET status='appealing' WHERE id=?", (question_id,))
            item = {
                "id": aid,
                "question_id": question_id,
                "student_no": s.no,
                "student_name": s.name,
                "reason": reason,
                "status": "pending",
                "created_at": now,
                "resolved_at": None,
            }
            self.appeals.appendleft(item)
        return item

    def resolve_appeal(self, appeal_id: int, approve: bool) -> dict[str, Any]:
        with self._lock:
            item = next((a for a in self.appeals if a["id"] == appeal_id), None)
            if not item:
                raise ValueError("申诉不存在")
            if item["status"] != "pending":
                raise ValueError("这条申诉已经处理过了")
            item["status"] = "approved" if approve else "rejected"
            item["resolved_at"] = time.time()
            self.db.execute(
                "UPDATE appeals SET status=?, resolved_at=? WHERE id=?",
                (item["status"], item["resolved_at"], appeal_id),
            )
            q = self.questions.get(item["question_id"])
            if q:
                q.status = "active"
                self.db.execute("UPDATE questions SET status='active' WHERE id=?", (q.id,))
        return item

    def withdraw_appeal(self, question_id: int, student_no: str) -> None:
        """Called when the student answers the question wrong again."""
        with self._lock:
            for a in self.appeals:
                if (
                    a["question_id"] == question_id
                    and a["student_no"] == student_no
                    and a["status"] == "pending"
                ):
                    a["status"] = "withdrawn"
                    self.db.execute(
                        "UPDATE appeals SET status='withdrawn' WHERE id=?", (a["id"],)
                    )
            q = self.questions.get(question_id)
            if q and q.status == "appealing":
                # only re-activate if no other pending appeal for this question
                if not any(
                    x["question_id"] == question_id and x["status"] == "pending"
                    for x in self.appeals
                ):
                    q.status = "active"
                    self.db.execute(
                        "UPDATE questions SET status='active' WHERE id=?", (question_id,)
                    )

    # ------------------------------------------------------------------ AI
    def ai_ask(self, s: Student, question: Question, text: str, reply: str) -> dict[str, Any]:
        key = (s.no, question.id)
        with self._ai_lock:
            used = self._ai_counts.get(key, 0)
            if used >= 3:
                raise ValueError("这题最多问 3 次 AI")
            self._ai_counts[key] = used + 1
            remaining = 2 - used
        now = time.time()
        with self._lock:
            for role, content in (("question", text), ("answer", reply)):
                self.db.execute(
                    "INSERT INTO ai_logs(student_no,student_name,question_id,role,content,created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (s.no, s.name, question.id, role, content, now),
                )
                self.ai_logs.appendleft(
                    {
                        "id": len(self.ai_logs) + 1,
                        "student_no": s.no,
                        "student_name": s.name,
                        "question_id": question.id,
                        "role": role,
                        "content": content,
                        "created_at": now,
                    }
                )
        return {"answer": reply, "remaining": remaining}

    # ------------------------------------------------------------------ battles
    def record_battle(
        self,
        *,
        code: str,
        mode: str,
        players: list[dict[str, Any]],
        winner_no: str | None,
        scores: dict[str, int],
        result: str,
        created_at: float,
        duration: float,
    ) -> None:
        now = time.time()
        bid = self.db.execute(
            "INSERT INTO battles(code,mode,players,winner_no,scores,result,created_at,duration) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                code,
                mode,
                json.dumps(players, ensure_ascii=False),
                winner_no,
                json.dumps(scores, ensure_ascii=False),
                result,
                created_at,
                duration,
            ),
        )
        self.battles.appendleft(
            {
                "id": bid,
                "code": code,
                "mode": mode,
                "players": players,
                "winner_no": winner_no,
                "scores": scores,
                "result": result,
                "created_at": created_at,
                "duration": duration,
            }
        )

    def recent_battles(self, limit: int = 60) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.battles)[:limit]

    # ------------------------------------------------------------------ state
    def state(
        self,
        s: Student,
        waiting: list[dict[str, Any]] | None = None,
        active_room: dict[str, Any] | None = None,
        paused_room: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        s.ensure_day()
        top, rank = self.leaderboard()
        settings = self.get_settings()
        return {
            "student": self.public_student(s, rank.get(s.no)),
            "settings": settings,
            "window": self.window_status(),
            "leaderboard": top,
            "training_top": self.training_leaderboard(),
            "waiting": waiting or [],
            "class_stats": self.class_stats(),
            "reports": list(self.reports)[:10],
            "active_room": active_room,
            "paused_room": paused_room,
            "wrong_count": self.unmastered_count(s),
            "coefficient": self.coefficient(s),
            "total": self.total_score(s),
            "server_time": time.time(),
        }

    # ------------------------------------------------------------------ health
    def health(self) -> dict[str, Any]:
        with self._lock:
            online = sum(1 for s in self.students.values() if s.online)
            in_battle = sum(1 for s in self.students.values() if s.in_battle)
            dirty = (
                len(self._dirty_stats)
                + len(self._dirty_wrong)
                + len(self._dirty_mastered)
            )
        return {
            "students": len(self.students),
            "online": online,
            "in_battle": in_battle,
            "questions": len(self.questions),
            "pending_writes": dirty,
            "uptime_s": round(time.time() - self._started_at, 1),
            "reports": len(self.reports),
            "battles": len(self.battles),
        }

    # ------------------------------------------------------------------ flusher
    def flush(self, force: bool = False) -> int:
        with self._dirty_lock:
            stats = set(self._dirty_stats)
            wrong = set(self._dirty_wrong)
            mastered = set(self._dirty_mastered)
            if not stats and not wrong and not mastered:
                return 0
            if not force and time.time() - self._last_flush < 1.0:
                return 0
            self._dirty_stats.clear()
            self._dirty_wrong.clear()
            self._dirty_mastered.clear()
            self._last_flush = time.time()

        student_rows = []
        wrong_rows = []
        mastered_rows = []
        now = time.time()
        for no in stats:
            s = self.students.get(no)
            if not s:
                continue
            student_rows.append(
                (
                    s.no,
                    s.battle_score,
                    s.training_score,
                    s.elimination_score,
                    s.games,
                    s.wins,
                    s.losses,
                    s.training_sessions,
                    s.stars,
                    s.must_change,
                    s.token_ver,
                )
            )
        for no, qid in wrong:
            s = self.students.get(no)
            if not s:
                continue
            w = s.wrong.get(qid)
            if not w:
                continue
            wrong_rows.append(
                (no, qid, w.wrong_count, w.streak, 1 if w.mastered else 0, w.last_choice, now)
            )
        for no, qid in mastered:
            s = self.students.get(no)
            if not s or qid not in s.mastered:
                continue
            mastered_rows.append((no, qid, now))
        try:
            with self.db.transaction() as conn:
                if student_rows:
                    # UPDATE (not INSERT ... ON CONFLICT): the NOT NULL name column
                    # makes an INSERT of only the stat columns fail even on conflict.
                    conn.executemany(
                        "UPDATE students SET battle_score=?,training_score=?,elimination_score=?,"
                        "games=?,wins=?,losses=?,training_sessions=?,stars=?,must_change=?,token_ver=? "
                        "WHERE student_no=?",
                        [
                            (
                                row[1], row[2], row[3], row[4], row[5],
                                row[6], row[7], row[8], row[9], row[10], row[0],
                            )
                            for row in student_rows
                        ],
                    )
                if wrong_rows:
                    conn.executemany(
                        "INSERT INTO wrong_answers(student_no,question_id,wrong_count,streak,mastered,last_choice,updated_at) "
                        "VALUES(?,?,?,?,?,?,?) ON CONFLICT(student_no,question_id) DO UPDATE SET "
                        "wrong_count=excluded.wrong_count,streak=excluded.streak,"
                        "mastered=excluded.mastered,last_choice=excluded.last_choice,"
                        "updated_at=excluded.updated_at",
                        wrong_rows,
                    )
                if mastered_rows:
                    conn.executemany(
                        "INSERT OR IGNORE INTO mastered(student_no,question_id,mastered_at) "
                        "VALUES(?,?,?)",
                        mastered_rows,
                    )
        except Exception:
            # put the work back so a transient DB error does not lose stats
            with self._dirty_lock:
                self._dirty_stats.update(stats)
                self._dirty_wrong.update(wrong)
                self._dirty_mastered.update(mastered)
            raise
        return len(student_rows) + len(wrong_rows) + len(mastered_rows)

    def flush_loop(self) -> None:
        import logging

        logger = logging.getLogger("store")
        while True:
            time.sleep(1.0)
            try:
                self.flush()
            except Exception:
                logger.exception("stats flush failed")


__all__ = [
    "Store",
    "Student",
    "Question",
    "WrongRecord",
    "hash_password",
    "verify_password",
    "valid_password",
]
