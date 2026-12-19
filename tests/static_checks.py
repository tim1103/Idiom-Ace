#!/usr/bin/env python3
"""Static acceptance checks for the touch/WebView/deploy requirements.

Checks:
  * no :hover rules and no title="..." tooltips (touch-only UI)
  * no mouseover/mouseenter JS handlers
  * no venv/virtualenv commands in docs
  * 100dvh fallbacks present
  * deploy/start scripts exist and start.sh uses python3 -m gunicorn
  * all Python files compile and all JS files pass node --check
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
errors: list[str] = []


def read(path: Path) -> str:
    return path.read_text("utf-8", errors="ignore")


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + (f" :: {detail}" if detail else ""))
    if not ok:
        errors.append(name)


css_files = list((ROOT / "app/static/css").glob("*.css"))
hover = []
for p in css_files:
    if ":hover" in read(p):
        hover.append(p.name)
check("no :hover CSS rules", not hover, ", ".join(hover))

title_attrs = []
for p in list((ROOT / "app/templates").rglob("*.html")) + list((ROOT / "app/static/js").glob("*.js")):
    if re.search(r'\btitle\s*=\s*"', read(p)):
        title_attrs.append(str(p.relative_to(ROOT)))
check("no title tooltip attributes", not title_attrs, ", ".join(title_attrs))

mouse = []
for p in (ROOT / "app/static/js").glob("*.js"):
    text = read(p)
    if "mouseover" in text or "mouseenter" in text or ".hover(" in text:
        mouse.append(p.name)
check("no mouse hover JS handlers", not mouse, ", ".join(mouse))

venv = []
for p in [ROOT / "README.md", * (ROOT / "docs").glob("*.md")]:
    text = read(p)
    if re.search(r"python3?\s+-m\s+venv|source\s+[^\s]*venv|\.venv/bin|virtualenv", text):
        venv.append(str(p.relative_to(ROOT)))
check("no venv/virtualenv commands in docs", not venv, ", ".join(venv))

css_text = "\n".join(read(p) for p in css_files)
check("100dvh fallback present", "100dvh" in css_text)
check("no hover media query", "hover: none" not in css_text and "(hover" not in css_text)

for name in ("deploy.sh", "deploy.bat", "start.sh", "stop.sh", "start.bat"):
    p = ROOT / name
    check(f"{name} exists", p.exists())
start_text = read(ROOT / "start.sh")
check("start.sh uses python3 -m gunicorn", "python3 -m gunicorn" in start_text)
check("start.sh sets ulimit", "ulimit -n" in start_text)
check("start.sh supports --foreground", "--foreground" in start_text)

bat_ok = True
for name in ("deploy.bat", "start.bat"):
    data = (ROOT / name).read_bytes()
    if (any(b >= 128 for b in data) or b"\r\n" not in data
            or b"\n" in data.replace(b"\r\n", b"")
            or b"chcp 65001" in data.lower()):
        bat_ok = False
check("Windows .bat ASCII+CRLF without chcp 65001", bat_ok)
check("requirements-windows.txt exists", (ROOT / "requirements-windows.txt").exists())

try:
    subprocess.run([sys.executable, "-m", "compileall", "-q", "app", "tests", "tools"],
                   cwd=ROOT, check=True, capture_output=True)
    check("python compileall", True)
except subprocess.CalledProcessError as exc:
    check("python compileall", False, exc.stderr.decode(errors="ignore")[-200:])

node = subprocess.run(["node", "--version"], capture_output=True, text=True)
if node.returncode == 0:
    bad = []
    for p in (ROOT / "app/static/js").glob("*.js"):
        r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True)
        if r.returncode != 0:
            bad.append(p.name + ": " + r.stderr[-120:])
    check("JS syntax (node --check)", not bad, "; ".join(bad))
else:
    print("SKIP node --check (node not installed)")

if errors:
    print(f"\n{len(errors)} check(s) failed: {errors}")
    raise SystemExit(1)
print("\nstatic checks passed")
