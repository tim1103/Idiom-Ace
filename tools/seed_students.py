#!/usr/bin/env python3
"""Seed load-test students into the SQLite database.

Run this while the server is STOPPED (the server loads students into memory at
startup), then start the server with the same DB_PATH.

Example:
    python tools/seed_students.py --db /tmp/load.db --count 1000 \
        --password 654321 --class-prefix 压测 --fast-settings
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Database  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/battle.db")
    ap.add_argument("--count", type=int, default=1000)
    ap.add_argument("--start-no", type=int, default=900001)
    ap.add_argument("--password", default="654321")
    ap.add_argument("--class-prefix", default="压测")
    ap.add_argument("--fast-settings", action="store_true",
                    help="set question_time=5 and pk_questions=2 for faster load runs")
    args = ap.parse_args()

    db = Database(args.db)
    pwd_hash = generate_password_hash(args.password, method="pbkdf2:sha256:20000")
    now = time.time()
    rows = []
    classes = [f"{args.class_prefix}一班", f"{args.class_prefix}二班", f"{args.class_prefix}三班"]
    for i in range(args.count):
        no = str(args.start_no + i)
        name = f"压测{args.start_no + i}"
        rows.append((no, name, classes[i % len(classes)], pwd_hash, 0, 0, now))

    with db.transaction() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO students"
            "(student_no,name,klass,pwd_hash,must_change,stars,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            rows,
        )
        if args.fast_settings:
            conn.executemany(
                "INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                [("question_time", "5"), ("pk_questions", "2"), ("training_questions", "10")],
            )
    total = db.query_one("SELECT COUNT(*) AS n FROM students")["n"]
    print(f"seeded {args.count} students into {args.db}; total students = {total}")
    print(f"login range: {args.start_no}..{args.start_no + args.count - 1}, password={args.password}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
