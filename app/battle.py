"""Room state machine, matchmaking and the realtime battle engine.

Concurrency notes
-----------------
* The registry is sharded (16 shards).  A room's own ``lock`` serialises its
  state machine; the global matchmaker lock is only held for queue operations.
* Timers are per-room background greenlets.  Answer resolution waits on an
  event instead of polling; when both players answer, the reveal happens
  immediately, which keeps the 0.5s response target.
* Broadcasts happen outside the room lock where practical.
"""
from __future__ import annotations

import json
import random
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from app.config import Config
from app.store import Question, Student, Store

AI_NO = "__ai__"
MODE_LABELS = {
    "random": "随机PK",
    "class": "班级混战",
    "training": "新手训练营",
    "revival": "复活模式",
}


def _energy(score: int) -> int:
    return max(0, min(100, 50 + score * 2))


@dataclass
class Answer:
    choice: int
    ts_ns: int
    correct: bool = False
    nonce: str = ""


@dataclass
class Player:
    no: str
    name: str
    klass: str
    is_ai: bool = False
    student: Student | None = None
    score: int = 0
    energy: int = 50
    answered: bool = False
    choice: int | None = None
    correct: bool | None = None
    connected: bool = True
    offline_since: float = 0.0
    status: str = "thinking"  # thinking|locked|correct|wrong|timeout|offline


@dataclass
class BattleRoom:
    code: str
    mode: str
    players: dict[str, Player]
    questions: list[Question]
    q_index: int = 0
    phase: str = "prepare"
    deadline: float = 0.0
    answers: dict[str, Answer] = field(default_factory=dict)
    nonces: set[str] = field(default_factory=set)
    rounds: list[dict[str, Any]] = field(default_factory=list)
    rematch_votes: set[str] = field(default_factory=set)
    rematch_code: str | None = None
    ready: set[str] = field(default_factory=set)
    paused: set[str] = field(default_factory=set)
    started: bool = False
    ended: bool = False
    end_at: float = 0.0
    created_at: float = 0.0
    started_at: float = 0.0
    result: dict[str, Any] | None = None
    last_result: dict[str, Any] | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)
    answer_event: threading.Event = field(default_factory=threading.Event)
    ai_correct: bool = True
    ai_delay: float = 0.0
    ai_answered: bool = False
    ai_label: str = "AI陪练"
    limit: int = 30
    winner_no: str | None = None
    reason: str = ""
    training_mastered: int = 0
    session_points: int = 0

    @property
    def is_solo(self) -> bool:
        return self.mode in ("training", "revival")

    @property
    def humans(self) -> list[str]:
        return [no for no in self.players if no != AI_NO]

    def public_question(self, q: Question) -> dict[str, Any]:
        return {"id": q.id, "stem": q.stem, "options": list(q.options)}


class _Shard:
    __slots__ = ("lock", "rooms")

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.rooms: dict[str, BattleRoom] = {}


class RoomRegistry:
    """Sharded room registry to keep lock contention low."""

    def __init__(self, shards: int = 16) -> None:
        self.n = max(1, shards)
        self.shards = [_Shard() for _ in range(self.n)]

    def _shard(self, code: str) -> _Shard:
        try:
            idx = int(code) % self.n
        except (TypeError, ValueError):
            idx = hash(code) % self.n
        return self.shards[idx]

    def add(self, room: BattleRoom) -> None:
        shard = self._shard(room.code)
        with shard.lock:
            shard.rooms[room.code] = room

    def get(self, code: str) -> BattleRoom | None:
        shard = self._shard(code)
        with shard.lock:
            return shard.rooms.get(code)

    def remove(self, code: str) -> BattleRoom | None:
        shard = self._shard(code)
        with shard.lock:
            return shard.rooms.pop(code, None)

    def all(self) -> list[BattleRoom]:
        out: list[BattleRoom] = []
        for shard in self.shards:
            with shard.lock:
                out.extend(shard.rooms.values())
        return out

    def count(self) -> int:
        total = 0
        for shard in self.shards:
            with shard.lock:
                total += len(shard.rooms)
        return total

    def active_count(self) -> int:
        return sum(1 for r in self.all() if not r.ended)


class _IndexShard:
    __slots__ = ("lock", "mapping")

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.mapping: dict[str, str] = {}


class PlayerIndex:
    """Sharded student_no -> room_code index."""

    def __init__(self, shards: int = 16) -> None:
        self.n = max(1, shards)
        self.shards = [_IndexShard() for _ in range(self.n)]

    def _shard(self, no: str) -> _IndexShard:
        return self.shards[hash(no) % self.n]

    def set(self, no: str, code: str) -> None:
        shard = self._shard(no)
        with shard.lock:
            shard.mapping[no] = code

    def get(self, no: str) -> str | None:
        shard = self._shard(no)
        with shard.lock:
            return shard.mapping.get(no)

    def clear(self, no: str) -> None:
        shard = self._shard(no)
        with shard.lock:
            shard.mapping.pop(no, None)

    def remove_code(self, code: str) -> None:
        for shard in self.shards:
            with shard.lock:
                for no, c in list(shard.mapping.items()):
                    if c == code:
                        shard.mapping.pop(no, None)


class Matchmaker:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.queues: dict[str, deque[str]] = {"random": deque(), "class": deque()}
        self.waiting: dict[str, dict[str, Any]] = {}

    def remove(self, no: str) -> None:
        with self.lock:
            self.waiting.pop(no, None)
            for q in self.queues.values():
                try:
                    q.remove(no)
                except ValueError:
                    pass

    def queued_mode(self, no: str) -> str | None:
        with self.lock:
            item = self.waiting.get(no)
            return item["mode"] if item else None

    def entries(self) -> list[dict[str, Any]]:
        with self.lock:
            return [
                {"no": no, "mode": item["mode"], "since": item["since"]}
                for no, item in list(self.waiting.items())
            ]

    def queue_size(self) -> dict[str, int]:
        with self.lock:
            return {mode: len(q) for mode, q in self.queues.items()}


class BattleService:
    def __init__(self, store: Store, cfg: Config, socketio: Any) -> None:
        self.store = store
        self.cfg = cfg
        self.socketio = socketio
        self.registry = RoomRegistry(16)
        self.index = PlayerIndex(16)
        self.mm = Matchmaker()
        self._rand = random.Random()
        self._war_reports: deque[dict[str, Any]] = deque(maxlen=20)
        self._war_lock = threading.Lock()
        self._challenge_pairs: set[tuple[str, str, str]] = set()
        self._started = False
        self.connections = 0
        self.sid_student: dict[str, str] = {}

    # ------------------------------------------------------------------ helpers
    def _emit_room(self, room: BattleRoom, event: str, data: dict[str, Any]) -> None:
        try:
            self.socketio.emit(event, data, room=room.code)
        except Exception:
            pass

    def _emit_to(self, no: str, event: str, data: dict[str, Any]) -> None:
        s = self.store.get_student(no)
        if not s or not s.sid:
            return
        try:
            self.socketio.emit(event, data, to=s.sid)
        except Exception:
            pass

    def _enter_socket_room(self, sid: str, code: str) -> None:
        try:
            self.socketio.server.enter_room(sid, code)
        except Exception:
            pass

    def _leave_socket_room(self, sid: str, code: str) -> None:
        try:
            self.socketio.server.leave_room(sid, code)
        except Exception:
            pass

    def _settings(self) -> dict[str, Any]:
        return self.store.get_settings()

    def _new_code(self) -> str:
        for _ in range(300):
            code = str(self._rand.randint(1000, 9999))
            if self.registry.get(code) is None:
                return code
        return str(self._rand.randint(100000, 999999))

    def _pick_questions(
        self, students: list[Student], count: int, mode: str
    ) -> list[Question]:
        active = self.store.active_questions()
        if not active:
            return []
        wrong_ids: set[int] = set()
        for s in students:
            for qid, rec in s.wrong.items():
                if not rec.mastered:
                    wrong_ids.add(qid)
        priority = [q for q in active if q.id in wrong_ids]
        others = [q for q in active if q.id not in wrong_ids]
        random.shuffle(priority)
        random.shuffle(others)
        if mode == "revival":
            # Revival cycles the student's wrong questions so the same item can
            # be answered correctly twice in one session (streak is per question).
            if not priority:
                return []
            out: list[Question] = []
            i = 0
            while len(out) < count:
                out.append(priority[i % len(priority)])
                i += 1
            return out
        take_priority = min(len(priority), max(1, count // 2))
        selected = priority[:take_priority] + others
        random.shuffle(selected)
        out: list[Question] = []
        seen: set[int] = set()
        for q in selected:
            if q.id not in seen:
                seen.add(q.id)
                out.append(q)
            if len(out) >= count:
                break
        return out

    # ------------------------------------------------------------------ matching
    def find_match(self, student: Student, mode: str) -> tuple[bool, str]:
        if mode not in ("random", "class"):
            mode = "random"
        settings = self._settings()
        if mode == "class" and not settings["class_brawl"]:
            return False, "老师还没有开启班级混战"
        window = self.store.window_status()
        if window["maintenance"]:
            return False, "系统正在维护，请稍等"
        if not window["open"]:
            return False, "还没到开战时间，先去训练营练手"
        active = self.active_room_for(student)
        if active:
            self._emit_to(
                student.no,
                "matched",
                {"code": active["code"], "mode": active["mode"], "resume": True},
            )
            return True, ""
        paused = self.paused_room_for(student)
        if paused:
            old = self.registry.get(paused["code"])
            if old and old.is_solo:
                self._finish(old, "abandoned", None)
                student.room_code = None
                self.index.clear(student.no)
        if self.mm.queued_mode(student.no):
            return True, "已经在匹配中"
        partner: Student | None = None
        with self.mm.lock:
            queue = self.mm.queues[mode]
            while queue:
                no = queue.popleft()
                self.mm.waiting.pop(no, None)
                other = self.store.get_student(no)
                if other and other.online and not other.room_code:
                    partner = other
                    break
            if partner is None:
                self.mm.waiting[student.no] = {"mode": mode, "since": time.time()}
                queue.append(student.no)
        if partner is not None:
            try:
                self._create_pk_room(student, partner, mode)
            except Exception:
                self._emit_to(student.no, "error", {"message": "题库没有可用题目"})
                return False, "题库没有可用题目"
            return True, ""
        self._emit_to(student.no, "queue", {"state": "waiting"})
        return True, ""

    def start_training(self, student: Student) -> tuple[bool, str]:
        paused = self.paused_room_for(student)
        if paused and paused["mode"] == "training":
            self._emit_to(
                student.no,
                "matched",
                {"code": paused["code"], "mode": "training", "resume": True},
            )
            return True, ""
        active = self.active_room_for(student)
        if active and active["mode"] == "training":
            self._emit_to(
                student.no,
                "matched",
                {"code": active["code"], "mode": "training", "resume": True},
            )
            return True, ""
        self.mm.remove(student.no)
        settings = self._settings()
        count = max(1, int(settings.get("training_questions") or self.cfg.training_questions))
        questions = self._pick_questions([student], count, "training")
        if not questions:
            return False, "题库还没有题目，请老师先添加题目"
        code = self._new_code()
        room = BattleRoom(
            code=code,
            mode="training",
            players={
                student.no: Player(student.no, student.name, student.klass, student=student),
                AI_NO: Player(AI_NO, "AI陪练", "AI", is_ai=True),
            },
            questions=questions,
            created_at=time.time(),
        )
        self._register_solo(room, student)
        return True, ""

    def start_revival(self, student: Student) -> tuple[bool, str]:
        paused = self.paused_room_for(student)
        if paused and paused["mode"] == "revival":
            self._emit_to(
                student.no,
                "matched",
                {"code": paused["code"], "mode": "revival", "resume": True},
            )
            return True, ""
        active = self.active_room_for(student)
        if active and active["mode"] == "revival":
            self._emit_to(
                student.no,
                "matched",
                {"code": active["code"], "mode": "revival", "resume": True},
            )
            return True, ""
        self.mm.remove(student.no)
        settings = self._settings()
        count = max(1, int(settings.get("training_questions") or self.cfg.training_questions))
        wrong_ids = [
            qid
            for qid, rec in student.wrong.items()
            if not rec.mastered and self.store.questions.get(qid)
            and self.store.questions[qid].status == "active"
        ]
        if not wrong_ids:
            return False, "背包里没有错题，先去训练营或随机PK吧"
        pool = [self.store.questions[qid] for qid in wrong_ids]
        random.shuffle(pool)
        code = self._new_code()
        revival_questions: list[Question] = []
        i = 0
        while len(revival_questions) < count:
            revival_questions.append(pool[i % len(pool)])
            i += 1
        room = BattleRoom(
            code=code,
            mode="revival",
            players={
                student.no: Player(student.no, student.name, student.klass, student=student),
                AI_NO: Player(AI_NO, "AI陪练", "AI", is_ai=True),
            },
            questions=revival_questions,
            created_at=time.time(),
        )
        self._register_solo(room, student)
        return True, ""

    def _register_solo(self, room: BattleRoom, student: Student) -> None:
        self.registry.add(room)
        self.index.set(student.no, room.code)
        student.room_code = room.code
        student.in_battle = True
        self._emit_to(
            student.no, "matched", {"code": room.code, "mode": room.mode, "resume": False}
        )

    def _create_pk_room(self, a: Student, b: Student, mode: str) -> BattleRoom:
        settings = self._settings()
        count = max(1, int(settings.get("pk_questions") or self.cfg.pk_questions))
        questions = self._pick_questions([a, b], count, mode)
        if not questions:
            raise RuntimeError("题库没有可用题目")
        code = self._new_code()
        room = BattleRoom(
            code=code,
            mode=mode,
            players={
                a.no: Player(a.no, a.name, a.klass, student=a),
                b.no: Player(b.no, b.name, b.klass, student=b),
            },
            questions=questions,
            created_at=time.time(),
        )
        self.registry.add(room)
        self.index.set(a.no, code)
        self.index.set(b.no, code)
        a.room_code = code
        b.room_code = code
        a.in_battle = True
        b.in_battle = True
        for s in (a, b):
            self._emit_to(
                s.no, "matched", {"code": code, "mode": mode, "resume": False}
            )
        return room

    def challenge(self, challenger: Student, target_no: str) -> tuple[bool, str]:
        if target_no == challenger.no:
            return False, "不能挑战自己"
        challenger.ensure_day()
        if challenger.challenge_count >= 10:
            return False, "今天最多挑战 10 位同学"
        today = challenger.today
        if (challenger.no, target_no, today) in self._challenge_pairs:
            return False, "这位同学今天已经挑战过了"
        target = self.store.get_student(target_no)
        if challenger.room_code:
            return False, "先离开当前房间再挑战"
        window = self.store.window_status()
        if window["maintenance"]:
            return False, "系统正在维护，请稍等"
        if not window["open"]:
            return False, "还没到开战时间，先去训练营练手"
        if not target or not target.online or target.room_code:
            return False, "对方现在不在等待中"
        if self.mm.queued_mode(target_no) is None:
            return False, "对方现在不在等待中"
        with self.mm.lock:
            # re-check inside the lock
            if target_no not in self.mm.waiting:
                return False, "对方刚刚离开了"
            self.mm.waiting.pop(target_no, None)
            for q in self.mm.queues.values():
                try:
                    q.remove(target_no)
                except ValueError:
                    pass
        self._create_pk_room(challenger, target, "random")
        challenger.challenge_count += 1
        self._challenge_pairs.add((challenger.no, target_no, today))
        return True, ""

    # ------------------------------------------------------------------ joining
    def enter_room(self, student: Student, code: str, sid: str) -> None:
        room = self.registry.get(code)
        if not room or student.no not in room.players:
            self._emit_to(
                student.no, "room_error", {"message": "房间不存在或你不在该房间"}
            )
            return
        student.room_code = code if not room.ended else None
        student.in_battle = not room.ended
        self.index.set(student.no, code)
        room.paused.discard(student.no)
        player = room.players[student.no]
        player.connected = True
        player.offline_since = 0.0
        self._enter_socket_room(sid, code)
        self._send_snapshot(room, student.no)
        if room.ended:
            return
        with room.lock:
            room.ready.add(student.no)
            humans = [n for n in room.players if n != AI_NO]
            ready = all(n in room.ready for n in humans)
        if ready:
            self._start_room(room)

    def _start_room(self, room: BattleRoom) -> None:
        with room.lock:
            if room.started or room.ended:
                return
            room.started = True
        self.socketio.start_background_task(self._run_room, room)

    def _send_snapshot(self, room: BattleRoom, viewer: str) -> None:
        try:
            self._emit_to(viewer, "room_state", self.snapshot(room, viewer))
        except Exception:
            pass

    def snapshot(self, room: BattleRoom, viewer: str) -> dict[str, Any]:
        with room.lock:
            q = room.questions[room.q_index] if room.q_index < len(room.questions) else None
            reveal = room.phase in ("reveal", "countdown", "ended")
            data: dict[str, Any] = {
                "code": room.code,
                "mode": room.mode,
                "mode_label": MODE_LABELS.get(room.mode, room.mode),
                "phase": room.phase,
                "q_index": room.q_index,
                "total": len(room.questions),
                "started": room.started,
                "ended": room.ended,
                "server_now": time.time(),
                "server_time": time.time(),
                "scores": {no: p.score for no, p in room.players.items()},
                "energy": {no: p.energy for no, p in room.players.items()},
                "players": [
                    self._player_view(p, viewer, reveal) for p in room.players.values()
                ],
                "you": viewer,
                "rematch": {
                    "votes": len(room.rematch_votes),
                    "needed": 2,
                    "voted": viewer in room.rematch_votes,
                    "code": room.rematch_code,
                },
                "training": {
                    "mastered": room.training_mastered,
                    "points": room.session_points,
                },
                "ai_label": room.ai_label,
            }
            if room.phase == "answer" and q is not None:
                data["question"] = room.public_question(q)
                data["remaining_ms"] = max(0, int((room.deadline - time.time()) * 1000))
                data["limit"] = room.limit
            elif room.phase == "prepare":
                data["question"] = None
            if reveal and room.last_result:
                data["last_result"] = room.last_result
                if q is not None:
                    data["question"] = q.to_dict()
            if room.phase == "ended":
                data["result"] = room.result
            return data

    def _player_view(self, p: Player, viewer: str, reveal: bool) -> dict[str, Any]:
        return {
            "no": p.no,
            "name": p.name,
            "class": p.klass,
            "is_ai": p.is_ai,
            "score": p.score,
            "energy": p.energy,
            "status": p.status,
            "connected": p.connected,
            "answered": p.answered,
            "choice": p.choice if (reveal or p.no == viewer) else None,
            "correct": p.correct if reveal else None,
        }

    # ------------------------------------------------------------------ answers
    def submit_answer(
        self,
        student: Student,
        code: str,
        q_index: int,
        choice: int,
        nonce: str,
    ) -> tuple[bool, str]:
        room = self.registry.get(code)
        if not room or student.no not in room.players:
            return False, "房间不存在或你不在该房间"
        if room.ended:
            return False, "本局已经结束"
        now_ms = int(time.time() * 1000)
        if now_ms - student.last_answer_ms < self.cfg.answer_rate_ms:
            return False, "点得太快了，稍等一下再答"
        student.last_answer_ms = now_ms
        with room.lock:
            if room.ended:
                return False, "本局已经结束"
            if room.phase != "answer":
                return False, "本题已经结束，等下一题"
            if int(q_index) != room.q_index:
                return False, "题目已经切换，请看新题"
            p = room.players[student.no]
            if p.answered:
                return False, "这题已经答过了，不能修改"
            try:
                choice = int(choice)
            except (TypeError, ValueError):
                return False, "选项不合法"
            if not 0 <= choice < 4:
                return False, "选项不合法"
            if nonce and nonce in room.nonces:
                return False, "重复提交"
            if nonce:
                room.nonces.add(nonce)
            p.answered = True
            p.choice = choice
            p.status = "locked"
            room.answers[student.no] = Answer(
                choice=choice, ts_ns=time.time_ns(), nonce=str(nonce or "")
            )
        self._emit_to(
            student.no,
            "answer_ack",
            {"ok": True, "locked": True, "q_index": q_index, "server_now": time.time()},
        )
        self._emit_opponent_status(room, student.no, "locked")
        if self._all_answered(room):
            room.answer_event.set()
        return True, ""

    def _all_answered(self, room: BattleRoom) -> bool:
        for no in room.players:
            if no == AI_NO and not room.is_solo:
                continue
            if no not in room.answers:
                return False
        return True

    def _emit_opponent_status(self, room: BattleRoom, actor: str, status: str) -> None:
        for no, p in room.players.items():
            if no == actor or no == AI_NO:
                continue
            self._emit_to(
                no,
                "opponent_status",
                {
                    "no": actor,
                    "name": room.players[actor].name,
                    "status": status,
                },
            )

    def _opponent_offline(self, room: BattleRoom, actor: str) -> None:
        for no in room.players:
            if no == actor or no == AI_NO:
                continue
            self._emit_to(
                no,
                "opponent_status",
                {"no": actor, "name": room.players[actor].name, "status": "offline"},
            )

    # ------------------------------------------------------------------ room loop
    def _run_room(self, room: BattleRoom) -> None:
        try:
            room.started_at = time.time()
            self._emit_room(
                room,
                "phase",
                {
                    "phase": "prepare",
                    "q_index": 0,
                    "total": len(room.questions),
                    "mode": room.mode,
                    "server_now": time.time(),
                },
            )
            self.socketio.sleep(1.2)
            while room.q_index < len(room.questions):
                if room.ended:
                    return
                self._start_question(room)
                remaining = max(0.2, room.deadline - time.time())
                room.answer_event.wait(remaining)
                if room.ended:
                    return
                self._resolve_question(room)
                if room.ended:
                    return
                self.socketio.sleep(4.0)
                if room.ended:
                    return
                room.q_index += 1
                if room.q_index >= len(room.questions):
                    break
                self._emit_room(
                    room,
                    "phase",
                    {
                        "phase": "countdown",
                        "q_index": room.q_index - 1,
                        "next_index": room.q_index,
                        "seconds": 3,
                        "server_now": time.time(),
                    },
                )
                self.socketio.sleep(3.0)
            self._finish(room, "completed")
        except Exception as exc:  # pragma: no cover - defensive
            try:
                if not room.ended:
                    self._finish(room, "error", None)
            except Exception:
                pass
            import logging

            logging.getLogger("battle").exception("battle loop crashed: %s", exc)

    def _start_question(self, room: BattleRoom) -> None:
        settings = self._settings()
        limit = max(5, int(settings.get("question_time") or self.cfg.question_time))
        with room.lock:
            if room.ended:
                return
            room.phase = "answer"
            room.limit = limit
            room.deadline = time.time() + limit
            room.answers.clear()
            room.nonces.clear()
            room.answer_event.clear()
            room.ai_answered = False
            for p in room.players.values():
                p.answered = False
                p.choice = None
                p.correct = None
                p.status = "thinking"
            q = room.questions[room.q_index]
            if room.is_solo:
                human = room.humans[0]
                student = room.players[human].student
                sessions = student.training_sessions if student else 0
                hard_after = int(settings.get("hard_after_sessions") or 20)
                if sessions < 5:
                    label, prob, delay = "简单", 0.55, (2.2, 4.2)
                elif sessions < hard_after:
                    label, prob, delay = "中等", 0.75, (1.2, 3.0)
                else:
                    label, prob, delay = "困难", 0.9, (0.6, 2.0)
                room.ai_label = f"AI陪练（{label}）"
                room.ai_correct = self._rand.random() < prob
                room.ai_delay = min(self._rand.uniform(*delay), max(0.4, limit - 2.0))
            data = {
                "phase": "answer",
                "q_index": room.q_index,
                "total": len(room.questions),
                "question": room.public_question(q),
                "limit": limit,
                "remaining_ms": int(limit * 1000),
                "server_now": time.time(),
                "ai_label": room.ai_label,
            }
        self._emit_room(room, "phase", data)
        if room.is_solo:
            self.socketio.start_background_task(
                self._ai_answer_task, room, room.q_index, room.ai_correct, room.ai_delay
            )

    def _ai_answer_task(
        self, room: BattleRoom, q_index: int, correct: bool, delay: float
    ) -> None:
        try:
            self.socketio.sleep(delay)
            with room.lock:
                if room.ended or room.phase != "answer" or room.q_index != q_index:
                    return
                if room.ai_answered:
                    return
                q = room.questions[q_index]
                ai = room.players.get(AI_NO)
                if not ai:
                    return
                choice = q.answer if correct else self._rand.choice(
                    [i for i in range(4) if i != q.answer]
                )
                room.answers[AI_NO] = Answer(choice=choice, ts_ns=time.time_ns(), correct=correct)
                ai.answered = True
                ai.choice = choice
                ai.correct = correct
                ai.status = "locked"
                room.ai_answered = True
                all_done = self._all_answered(room)
            self._emit_opponent_status(room, AI_NO, "locked")
            if all_done:
                room.answer_event.set()
        except Exception:
            pass

    def _resolve_question(self, room: BattleRoom) -> None:
        with room.lock:
            if room.ended or room.phase != "answer":
                return
            q = room.questions[room.q_index]
            answers = dict(room.answers)
            correct_nos = [no for no, a in answers.items() if a.choice == q.answer]
            first = (
                min(correct_nos, key=lambda n: answers[n].ts_ns) if correct_nos else None
            )
            outcomes: dict[str, dict[str, Any]] = {}
            for no in room.players:
                a = answers.get(no)
                if a is None:
                    outcomes[no] = {
                        "status": "timeout",
                        "choice": None,
                        "correct": False,
                        "delta": 0,
                    }
                elif a.choice == q.answer:
                    if no == first:
                        outcomes[no] = {
                            "status": "correct",
                            "choice": a.choice,
                            "correct": True,
                            "delta": 10,
                        }
                    else:
                        outcomes[no] = {
                            "status": "correct_second",
                            "choice": a.choice,
                            "correct": True,
                            "delta": 0,
                        }
                else:
                    outcomes[no] = {
                        "status": "wrong",
                        "choice": a.choice,
                        "correct": False,
                        "delta": -5,
                    }
            # a wrong answer transfers 5 points to the opponent
            for no, o in list(outcomes.items()):
                if o["status"] == "wrong":
                    for other in room.players:
                        if other != no:
                            outcomes[other]["delta"] += 5
            if room.is_solo:
                for no, o in outcomes.items():
                    if no != AI_NO:
                        o["delta"] = 0
                outcomes[AI_NO]["delta"] = 0

            for no, o in outcomes.items():
                p = room.players.get(no)
                if not p:
                    continue
                if room.mode in ("random", "class"):
                    p.score += o["delta"]
                p.choice = o["choice"]
                p.correct = o["correct"]
                p.status = o["status"]
                p.answered = no in answers
                p.energy = _energy(p.score)

            for no in room.humans:
                student = room.players[no].student
                a = answers.get(no)
                if not student or a is None:
                    continue
                if a.choice == q.answer:
                    res = self.store.record_correct(student, q.id, room.mode)
                    outcomes[no]["mastered"] = res["mastered"]
                    outcomes[no]["points"] = res["points"]
                    if room.is_solo:
                        room.session_points += res["points"]
                        if res["mastered"]:
                            room.training_mastered += 1
                else:
                    self.store.record_wrong(student, q.id, a.choice)
                    self.store.withdraw_appeal(q.id, student.no)
            if room.is_solo:
                human_no = room.humans[0] if room.humans else None
                if human_no and room.players[human_no].student:
                    if room.mode == "training":
                        room.players[human_no].score = room.players[human_no].student.training_score
                    else:
                        room.players[human_no].score = room.players[human_no].student.elimination_score
                    room.players[human_no].energy = _energy(room.players[human_no].score)

            # AI display score (not used for the leaderboard)
            if room.is_solo:
                ai = room.players.get(AI_NO)
                if ai and AI_NO in answers:
                    if answers[AI_NO].choice == q.answer:
                        ai.score += 10
                    ai.energy = _energy(ai.score)

            room.phase = "reveal"
            room.rounds.append(
                {
                    "i": room.q_index,
                    "winner": first,
                    "outcomes": {
                        no: {"status": o["status"], "choice": o["choice"]}
                        for no, o in outcomes.items()
                    },
                }
            )
            data = {
                "phase": "reveal",
                "q_index": room.q_index,
                "total": len(room.questions),
                "question": q.to_dict(),
                "correct_index": q.answer,
                "correct_text": q.options[q.answer],
                "explanation": q.explanation,
                "outcomes": outcomes,
                "scores": {no: p.score for no, p in room.players.items()},
                "energy": {no: p.energy for no, p in room.players.items()},
                "server_now": time.time(),
            }
            room.last_result = data
        self._emit_room(room, "phase", data)

    # ------------------------------------------------------------------ finish
    def _finish(
        self,
        room: BattleRoom,
        reason: str,
        winner_no: str | None = None,
    ) -> None:
        with room.lock:
            if room.ended:
                return
            humans = room.humans
            if winner_no is None and reason == "completed" and room.mode in ("random", "class"):
                if len(humans) == 2:
                    a, b = humans
                    if room.players[a].score > room.players[b].score:
                        winner_no = a
                    elif room.players[b].score > room.players[a].score:
                        winner_no = b
            now = time.time()
            room.ended = True
            room.phase = "ended"
            room.end_at = now
            for no in humans:
                if room.players[no].student:
                    room.players[no].student.in_battle = False
                    # release the seat immediately so the student can start a
                    # new match without waiting for the 5-minute room cleanup
                    room.players[no].student.room_code = None
            room.reason = reason
            room.winner_no = winner_no
            for p in room.players.values():
                if p.is_ai:
                    continue
                p.energy = _energy(p.score)
                p.status = "offline" if not p.connected else p.status

            training_stats: dict[str, Any] = {}
            if room.mode in ("random", "class"):
                for no in humans:
                    s = room.players[no].student
                    if not s:
                        continue
                    delta = room.players[no].score
                    won = winner_no == no
                    draw = winner_no is None
                    self.store.apply_battle_result(s, delta, won, draw)
                players = [
                    {
                        "no": no,
                        "name": room.players[no].name,
                        "class": room.players[no].klass,
                        "score": room.players[no].score,
                        "connected": room.players[no].connected,
                    }
                    for no in humans
                ]
                self.store.record_battle(
                    code=room.code,
                    mode=room.mode,
                    players=players,
                    winner_no=winner_no,
                    scores={no: room.players[no].score for no in humans},
                    result=("draw" if winner_no is None else "win"),
                    created_at=room.started_at or room.created_at,
                    duration=max(0.0, now - (room.started_at or now)),
                )
            elif room.mode == "training" and humans:
                s = room.players[humans[0]].student
                if s:
                    self.store.finish_training(s)
                training_stats = {
                    "mastered": room.training_mastered,
                    "points": room.session_points,
                    "sessions": s.training_sessions if s else 0,
                }

            room.result = {
                "winner_no": winner_no,
                "draw": winner_no is None,
                "reason": reason,
                "scores": {no: room.players[no].score for no in humans},
                "players": {
                    no: {
                        "no": no,
                        "name": room.players[no].name,
                        "class": room.players[no].klass,
                        "score": room.players[no].score,
                        "connected": room.players[no].connected,
                    }
                    for no in room.players
                },
                "rounds": room.rounds,
                "training": training_stats,
                "duration": round(max(0.0, now - (room.started_at or now)), 1),
                "server_time": now,
            }
            result = room.result
        self._emit_room(
            room, "phase", {"phase": "ended", "result": result, "server_now": time.time()}
        )
        if room.mode in ("random", "class") and len(humans) == 2:
            self._queue_war_report(room, winner_no)

    def _queue_war_report(self, room: BattleRoom, winner_no: str | None) -> None:
        a, b = room.humans[:2]
        pa, pb = room.players[a], room.players[b]
        report = {
            "a": {"no": a, "name": pa.name, "class": pa.klass},
            "b": {"no": b, "name": pb.name, "class": pb.klass},
            "winner_no": winner_no,
            "draw": winner_no is None,
            "mode": room.mode,
            "scores": {a: pa.score, b: pb.score},
            "at": time.time(),
        }
        with self._war_lock:
            self._war_reports.append(report)

    # ------------------------------------------------------------------ rematch
    def rematch(self, student: Student, code: str) -> tuple[bool, str]:
        room = self.registry.get(code)
        if not room or student.no not in room.players:
            return False, "房间不存在或你不在该房间"
        if not room.ended:
            return False, "本局还没有结束"
        humans = room.humans
        if len(humans) < 2:
            return False, "对手已经离开，无法重赛"
        other = [n for n in humans if n != student.no][0]
        other_student = self.store.get_student(other)
        if not other_student or not other_student.online:
            return False, "对方已经离开，无法重赛"
        with room.lock:
            room.rematch_votes.add(student.no)
            votes = len(room.rematch_votes)
            if votes < 2:
                self._emit_room(
                    room,
                    "rematch_update",
                    {"votes": votes, "needed": 2, "voted": list(room.rematch_votes)},
                )
                return True, "已发出『不服再来』，等对方回应"
            if room.rematch_code:
                return True, ""
            settings = self._settings()
            count = max(1, int(settings.get("pk_questions") or self.cfg.pk_questions))
            questions = self._pick_questions(
                [self.store.get_student(n) for n in humans if self.store.get_student(n)]
                or [],
                count,
                "random",
            )
            if not questions:
                return False, "题库没有可用题目"
            new_code = self._new_code()
            new_room = BattleRoom(
                code=new_code,
                mode="random",
                players={
                    no: Player(
                        no,
                        room.players[no].name,
                        room.players[no].klass,
                        student=self.store.get_student(no),
                    )
                    for no in humans
                },
                questions=questions,
                created_at=time.time(),
            )
            self.registry.add(new_room)
            for no in humans:
                self.index.set(no, new_code)
                s = self.store.get_student(no)
                if s:
                    s.room_code = new_code
            room.rematch_code = new_code
        for no in humans:
            self._emit_to(
                no,
                "matched",
                {"code": new_code, "mode": "random", "resume": False, "rematch": True},
            )
        return True, ""

    # ------------------------------------------------------------------ leave / disconnect
    def leave_to_lobby(self, student: Student, code: str) -> tuple[bool, str]:
        """Back-to-lobby: solo modes stay resumable, PK forfeits."""
        room = self.registry.get(code)
        if not room or student.no not in room.players:
            student.room_code = None
            self.index.clear(student.no)
            return False, "房间不存在"
        if room.ended:
            student.room_code = None
            student.in_battle = False
            self.index.clear(student.no)
            self._leave_socket_room(student.sid or "", code)
            self._emit_to(student.no, "left", {"message": "本局已结束"})
            return True, ""
        if room.is_solo:
            room.paused.add(student.no)
            student.in_battle = False
            self._leave_socket_room(student.sid or "", code)
            self._emit_to(student.no, "left", {"message": "已回到大厅，本局可继续"})
            return True, ""
        humans = room.humans
        other = [n for n in humans if n != student.no]
        winner = other[0] if other else None
        self._finish(room, "leave", winner)
        student.room_code = None
        student.in_battle = False
        self.index.clear(student.no)
        self._leave_socket_room(student.sid or "", code)
        self._emit_to(student.no, "left", {"message": "已退出本局"})
        return True, ""

    def leave_room(self, student: Student, code: str) -> tuple[bool, str]:
        room = self.registry.get(code)
        if not room or student.no not in room.players:
            student.room_code = None
            self.index.clear(student.no)
            return False, "房间不存在"
        if room.ended:
            student.room_code = None
            student.in_battle = False
            self.index.clear(student.no)
            self._leave_socket_room(student.sid or "", code)
            self._emit_to(student.no, "left", {"message": "已退出本局"})
            return True, ""
        humans = room.humans
        other = [n for n in humans if n != student.no]
        winner = other[0] if other else None
        self._finish(room, "leave", winner)
        student.room_code = None
        student.in_battle = False
        self.index.clear(student.no)
        self._leave_socket_room(student.sid or "", code)
        self._emit_to(student.no, "left", {"message": "已退出本局"})
        return True, ""

    def detach(self, sid: str, no: str) -> None:
        student = self.store.get_student(no)
        if not student:
            return
        if student.sid and student.sid != sid:
            return
        with self.store._lock:
            student.online = False
            student.sid = None
        self.mm.remove(no)
        code = student.room_code
        room = self.registry.get(code) if code else None
        if room and not room.ended and student.no in room.players:
            p = room.players[student.no]
            p.connected = False
            p.offline_since = time.time()
            self._opponent_offline(room, student.no)

    def attach(self, student: Student, sid: str) -> None:
        with self.store._lock:
            student.online = True
            student.sid = sid
            student.last_seen = time.time()
        code = student.room_code
        if code:
            room = self.registry.get(code)
            if room and not room.ended and student.no in room.players:
                p = room.players[student.no]
                p.connected = True
                p.offline_since = 0.0

    # ------------------------------------------------------------------ lobby info
    def active_room_for(self, student: Student) -> dict[str, Any] | None:
        code = student.room_code
        if not code:
            return None
        room = self.registry.get(code)
        if not room or room.ended or room.phase == "ended":
            return None
        if student.no in room.paused:
            return None
        return {
            "code": room.code,
            "mode": room.mode,
            "mode_label": MODE_LABELS.get(room.mode, room.mode),
            "phase": room.phase,
            "q_index": room.q_index,
            "total": len(room.questions),
        }

    def paused_room_for(self, student: Student) -> dict[str, Any] | None:
        code = student.room_code
        if not code:
            return None
        room = self.registry.get(code)
        if not room or room.ended or student.no not in room.paused:
            return None
        return {
            "code": room.code,
            "mode": room.mode,
            "mode_label": MODE_LABELS.get(room.mode, room.mode),
            "phase": room.phase,
        }

    def waiting_list(self) -> list[dict[str, Any]]:
        out = []
        for entry in self.mm.entries():
            s = self.store.get_student(entry["no"])
            if not s:
                continue
            out.append(
                {
                    "no": s.no,
                    "name": s.name,
                    "class": s.klass,
                    "mode": entry["mode"],
                    "since": entry["since"],
                    "waiting_s": round(time.time() - entry["since"], 1),
                }
            )
        out.sort(key=lambda x: x["since"])
        return out

    # ------------------------------------------------------------------ sweeper
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self.socketio.start_background_task(self._sweep_loop)
        self.socketio.start_background_task(self._war_report_loop)
        self.socketio.start_background_task(self.store.flush_loop)

    def _war_report_loop(self) -> None:
        while True:
            self.socketio.sleep(3.8)
            report = None
            with self._war_lock:
                if self._war_reports:
                    report = self._war_reports.popleft()
            if report:
                try:
                    self.socketio.emit("war_report", report)
                except Exception:
                    pass

    def _sweep_loop(self) -> None:
        tick = 0
        while True:
            self.socketio.sleep(5.0)
            tick += 1
            try:
                self._check_rooms()
                if tick % 3 == 0:
                    self._cleanup()
                if tick % 6 == 0:
                    self._log_stats()
            except Exception:
                import logging

                logging.getLogger("battle").exception("sweep failed")

    def _check_rooms(self) -> None:
        now = time.time()
        grace = self.cfg.reconnect_grace
        for room in self.registry.all():
            if room.ended:
                continue
            if room.mode in ("random", "class"):
                offline = [
                    n
                    for n in room.humans
                    if not room.players[n].connected
                    and room.players[n].offline_since
                    and now - room.players[n].offline_since > grace
                ]
                if len(offline) == len(room.humans):
                    self._finish(room, "abandoned", None)
                elif offline:
                    other = [n for n in room.humans if n not in offline]
                    winner = other[0] if other else None
                    self._finish(room, "forfeit", winner)
            else:
                human = room.humans[0] if room.humans else None
                if (
                    human
                    and not room.players[human].connected
                    and room.players[human].offline_since
                    and now - room.players[human].offline_since > max(180, grace * 4)
                ):
                    self._finish(room, "abandoned", None)
        # matchmaker timeouts
        for entry in self.mm.entries():
            if now - entry["since"] > self.cfg.match_timeout:
                self.mm.remove(entry["no"])
                self._emit_to(
                    entry["no"], "queue_timeout", {"message": "等待太久，已退出匹配"}
                )

    def _cleanup(self) -> None:
        now = time.time()
        for room in self.registry.all():
            remove = False
            if room.ended and now - room.end_at > 120:
                remove = True
            elif not room.started and now - room.created_at > 120:
                remove = True
            elif room.ended and room.is_solo and now - room.end_at > 120:
                remove = True
            if remove:
                code = room.code
                self.registry.remove(code)
                self.index.remove_code(code)
                for no in room.humans:
                    s = self.store.get_student(no)
                    if s and s.room_code == code:
                        s.room_code = None
                        s.in_battle = False
                        s.in_battle = False

    def _log_stats(self) -> None:
        import logging

        health = self.store.health()
        try:
            import resource

            rss = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
        except Exception:
            rss = "n/a"  # Windows has no resource module
        logging.getLogger("battle").info(
            "stats online=%s in_battle=%s rooms=%s waiting=%s rss=%sMB",
            health["online"],
            health["in_battle"],
            self.registry.count(),
            sum(self.mm.queue_size().values()),
            rss,
        )

    def stats(self) -> dict[str, Any]:
        health = self.store.health()
        try:
            import resource

            health["rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
        except Exception:
            pass
        health.update(
            {
                "rooms": self.registry.count(),
                "active_rooms": self.registry.active_count(),
                "queue": self.mm.queue_size(),
                "waiting": len(self.mm.waiting),
                "connections": self.connections,
                "max_connections": self.cfg.max_connections,
            }
        )
        return health
