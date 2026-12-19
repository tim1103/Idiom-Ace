#!/usr/bin/env python3
"""Async load test for 词林奇才 · 对战.

The test logs in N students, opens N Socket.IO WebSocket connections, then
either holds them (idle) or continuously matches, answers and replays battles
(active).  It records login / connect / auth / answer-ack / reveal latencies,
error counts and periodic /api/health samples.

Prerequisites:
    pip install aiohttp python-socketio
    # seed students first (server must be stopped):
    python tools/seed_students.py --db /tmp/load.db --count 1000 \
        --password 654321 --fast-settings
    # start the server with DB_PATH=/tmp/load.db (see README)
    ulimit -n 65535

Examples:
    python tests/load_test.py --count 1000 --mode idle --duration 60
    python tests/load_test.py --count 300 --mode active --duration 120
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import random
import resource
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import aiohttp
import socketio

try:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(65535, hard), hard))
except Exception:
    pass

logging.getLogger("engineio").setLevel(logging.WARNING)
logging.getLogger("socketio").setLevel(logging.WARNING)

METRICS: dict[str, list[float]] = {
    "login_ms": [],
    "connect_ms": [],
    "auth_ms": [],
    "ack_ms": [],
    "result_ms": [],
    "ping_ms": [],
}
COUNTS = {
    "clients": 0,
    "login_ok": 0,
    "connect_ok": 0,
    "auth_ok": 0,
    "answers": 0,
    "battles": 0,
    "errors": 0,
    "timeouts": 0,
    "reconnects": 0,
}
ERRORS: dict[str, int] = {}


def err(kind: str) -> None:
    COUNTS["errors"] += 1
    ERRORS[kind] = ERRORS.get(kind, 0) + 1


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    k = (len(values) - 1) * p / 100.0
    f = int(k)
    c = min(f + 1, len(values) - 1)
    return round(values[f] + (values[c] - values[f]) * (k - f), 2)


class Client:
    def __init__(self, no: str, password: str, base: str, socket_path: str) -> None:
        self.no = no
        self.password = password
        self.base = base
        self.socket_path = socket_path
        self.sio: socketio.AsyncClient | None = None
        self.q: asyncio.Queue = asyncio.Queue()
        self.pending: list[tuple[str, Any]] = []
        self.token = ""
        self.connected = False
        self.authed = False

    def _bind(self) -> None:
        assert self.sio is not None
        events = (
            "welcome", "queue", "matched", "room_state", "phase", "answer_ack",
            "opponent_status", "rematch_update", "app_error", "left", "room_error",
            "queue_timeout", "pong",
        )
        for ev in events:
            self.sio.on(ev, lambda d, ev=ev: self.q.put_nowait((ev, d)))

    async def login(self, session: aiohttp.ClientSession) -> bool:
        t0 = time.perf_counter()
        try:
            async with session.post(
                self.base + "api/login",
                json={"no": self.no, "password": self.password},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status != 200 or not data.get("ok"):
                    err("login_" + str(resp.status))
                    return False
                self.token = data["token"]
                METRICS["login_ms"].append((time.perf_counter() - t0) * 1000)
                COUNTS["login_ok"] += 1
                return True
        except Exception:
            err("login_exception")
            return False

    async def connect(self) -> bool:
        self.sio = socketio.AsyncClient(reconnection=False, logger=False)
        self._bind()
        t0 = time.perf_counter()
        try:
            await asyncio.wait_for(
                self.sio.connect(
                    self.base,
                    socketio_path=self.socket_path,
                    transports=["websocket"],
                    wait=True,
                ),
                timeout=15,
            )
            METRICS["connect_ms"].append((time.perf_counter() - t0) * 1000)
            COUNTS["connect_ok"] += 1
            self.connected = True
            return True
        except Exception:
            err("connect")
            return False

    async def auth(self) -> bool:
        assert self.sio is not None
        t0 = time.perf_counter()
        try:
            await self.sio.emit("auth", {"token": self.token})
            ev, _ = await self.wait(("welcome", "auth_error"), timeout=15)
            if ev != "welcome":
                err("auth_rejected")
                return False
            METRICS["auth_ms"].append((time.perf_counter() - t0) * 1000)
            COUNTS["auth_ok"] += 1
            self.authed = True
            return True
        except Exception:
            err("auth_timeout")
            return False

    async def wait(self, events: tuple[str, ...], timeout: float = 10.0) -> tuple[str, Any]:
        for i, (ev, d) in enumerate(self.pending):
            if ev in events:
                return self.pending.pop(i)
        end = time.perf_counter() + timeout
        while True:
            remaining = end - time.perf_counter()
            if remaining <= 0:
                raise TimeoutError(f"waiting for {events}")
            ev, d = await asyncio.wait_for(self.q.get(), remaining)
            if ev in events:
                return ev, d
            self.pending.append((ev, d))

    async def close(self) -> None:
        if self.sio:
            try:
                await self.sio.disconnect()
            except Exception:
                pass
        self.connected = False

    async def recover(self) -> None:
        COUNTS["reconnects"] += 1
        await self.close()
        await asyncio.sleep(1)
        if await self.connect():
            await self.auth()

    async def active_loop(self, end: float) -> None:
        assert self.sio is not None
        while time.perf_counter() < end:
            try:
                self.pending.clear()
                await self.sio.emit("find_match", {"mode": "random"})
                ev, d = await self.wait(("matched", "queue_timeout", "app_error"), timeout=20)
                if ev != "matched":
                    err("match_" + ev)
                    await asyncio.sleep(1)
                    continue
                code = d.get("code", "")
                await self.sio.emit("enter_room", {"code": code})
                self.pending.clear()
                last_answer = 0.0
                while time.perf_counter() < end:
                    ev, d = await self.wait(("phase", "app_error", "left", "room_error"), timeout=25)
                    if ev != "phase":
                        err("room_" + ev)
                        break
                    phase = d.get("phase")
                    if phase == "answer":
                        choice = random.randrange(4)
                        t0 = time.perf_counter()
                        await self.sio.emit(
                            "answer",
                            {
                                "code": code,
                                "q": d.get("q_index", 0),
                                "choice": choice,
                                "nonce": f"{self.no}-{d.get('q_index', 0)}-{t0}",
                            },
                        )
                        ev2, ack = await self.wait(("answer_ack", "app_error"), timeout=8)
                        if ev2 != "answer_ack" or not ack.get("ok"):
                            err("answer_rejected")
                        METRICS["ack_ms"].append((time.perf_counter() - t0) * 1000)
                        COUNTS["answers"] += 1
                        last_answer = time.perf_counter()
                    elif phase == "reveal":
                        if last_answer:
                            METRICS["result_ms"].append((time.perf_counter() - last_answer) * 1000)
                    elif phase == "ended":
                        COUNTS["battles"] += 1
                        break
                await asyncio.sleep(random.uniform(0.2, 0.8))
            except TimeoutError:
                COUNTS["timeouts"] += 1
                err("timeout")
                await self.recover()
            except Exception:
                err("active_exception")
                await self.recover()

    async def idle_loop(self, end: float) -> None:
        assert self.sio is not None
        while time.perf_counter() < end:
            try:
                t0 = time.perf_counter()
                await self.sio.emit("ping")
                await self.wait(("pong",), timeout=8)
                METRICS["ping_ms"].append((time.perf_counter() - t0) * 1000)
                await asyncio.sleep(random.uniform(15, 25))
            except Exception:
                err("idle_timeout")
                await self.recover()


async def run_client(client: Client, session: aiohttp.ClientSession, end: float, mode: str) -> None:
    COUNTS["clients"] += 1
    if not await client.login(session):
        return
    if not await client.connect():
        return
    if not await client.auth():
        return
    try:
        if mode == "active":
            await client.active_loop(end)
        else:
            await client.idle_loop(end)
    finally:
        await client.close()


async def health_sampler(session: aiohttp.ClientSession, url: str, end: float) -> list[dict]:
    samples: list[dict] = []
    while time.perf_counter() < end:
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                data = await resp.json(content_type=None)
                samples.append(
                    {
                        "t": round(time.time(), 1),
                        "online": data.get("online"),
                        "connections": data.get("connections"),
                        "rooms": data.get("rooms"),
                        "active_rooms": data.get("active_rooms"),
                        "in_battle": data.get("in_battle"),
                        "rss_mb": data.get("rss_mb"),
                    }
                )
        except Exception:
            pass
        await asyncio.sleep(10)
    return samples


def summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "avg": round(statistics.mean(values), 2),
        "p50": pct(values, 50),
        "p95": pct(values, 95),
        "p99": pct(values, 99),
        "max": round(max(values), 2),
    }


async def main_async() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8792")
    ap.add_argument("--path", default="/battle/")
    ap.add_argument("--count", type=int, default=300)
    ap.add_argument("--duration", type=int, default=60)
    ap.add_argument("--ramp", type=int, default=20)
    ap.add_argument("--start-no", type=int, default=900001)
    ap.add_argument("--password", default="654321")
    ap.add_argument("--mode", choices=("idle", "active"), default="active")
    ap.add_argument("--report", default="")
    args = ap.parse_args()

    base = args.base.rstrip("/") + "/"
    path = args.path if args.path.endswith("/") else args.path + "/"
    socket_path = path.strip("/") + "/socket.io"
    report_path = args.report or (
        f"tests/results/load_{args.mode}_{args.count}_"
        f"{time.strftime('%Y%m%d_%H%M%S')}.json"
    )
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)

    start = time.perf_counter()
    end = start + args.duration
    random.seed(42)
    connector = aiohttp.TCPConnector(limit=0, ttl_dns_cache=300)
    async with aiohttp.ClientSession(connector=connector) as session:
        sampler = asyncio.create_task(health_sampler(session, base + path + "api/health", end))
        clients = [
            Client(str(args.start_no + i), args.password, base + path, socket_path)
            for i in range(args.count)
        ]
        tasks = []
        delay = args.ramp / max(1, args.count)
        for client in clients:
            tasks.append(asyncio.create_task(run_client(client, session, end, args.mode)))
            if delay:
                await asyncio.sleep(delay)
        await asyncio.gather(*tasks, return_exceptions=True)
        samples = await sampler

    report = {
        "meta": {
            "base": args.base,
            "path": args.path,
            "count": args.count,
            "mode": args.mode,
            "duration_s": args.duration,
            "ramp_s": args.ramp,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "host": platform.node(),
            "cpu_count": os.cpu_count(),
        },
        "counts": COUNTS,
        "errors": ERRORS,
        "latency": {k: summary(v) for k, v in METRICS.items()},
        "health_samples": samples,
    }
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps(report["latency"], ensure_ascii=False, indent=2))
    print("counts:", json.dumps(COUNTS, ensure_ascii=False))
    print("errors:", json.dumps(ERRORS, ensure_ascii=False))
    if samples:
        print("final health:", json.dumps(samples[-1], ensure_ascii=False))
    print("report:", report_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
