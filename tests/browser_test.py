#!/usr/bin/env python3
"""Browser acceptance test (Playwright) for 词林奇才 · 对战.

Covers the student journey at 960x543 CSS px / DPR 2 with touch enabled:
  * login with the custom numeric keypad, first-login password change
  * lobby layout and no horizontal overflow
  * training battle: answer, lock, reveal
  * two clients matched into one PK room, reload/reconnect, result, rematch
  * invalid room access (a third student)
  * backpack: ask AI + submit an appeal
  * maintenance overlay

Prerequisites:
    pip install playwright && playwright install chromium
    # a running server with demo students (default passwords 123456), e.g.:
    #   DB_PATH=/tmp/browser.db SEED_DEMO=1 RECONNECT_GRACE=8 \
    #   PORT=8792 BASE_PATH=/battle/ python run.py
    python tests/browser_test.py --base http://127.0.0.1:8792

Writes tests/results/browser/report.json and screenshots.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.request
import http.cookiejar
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8792"
PATH = "/battle/"
OUT = Path("tests/results/browser")
CHECKS: list[dict[str, Any]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f" :: {detail}" if detail else ""))


def type_digits(page, sel: str, digits: str) -> None:
    if page.evaluate("document.querySelector('#keypad').hidden"):
        page.tap(sel)
        page.wait_for_timeout(100)
    for d in digits:
        page.tap(f'.key[data-key="{d}"]')
        page.wait_for_timeout(12)
    page.tap("#keypadClose")
    page.wait_for_timeout(80)


def login(page, no: str, first_pwd: str = "123456", new_pwd: str = "654321") -> bool:
    page.goto(BASE + PATH, wait_until="networkidle")
    page.evaluate("window.APP && window.APP.clearToken()")
    page.reload(wait_until="networkidle")
    type_digits(page, "#studentNo", no)
    type_digits(page, "#password", first_pwd)
    page.tap("#loginBtn")
    page.wait_for_timeout(900)
    if page.evaluate(
        "!!document.querySelector('#changeCard') && "
        "!document.querySelector('#changeCard').classList.contains('hidden')"
    ):
        type_digits(page, "#newPwd", new_pwd)
        type_digits(page, "#newPwd2", new_pwd)
        page.tap("#changeBtn")
        page.wait_for_url("**/lobby/", timeout=10000)
        return True
    if page.url.rstrip("/").endswith("/lobby"):
        return True
    # retry with the changed password
    page.evaluate("document.querySelector('#password').value=''")
    type_digits(page, "#password", new_pwd)
    page.tap("#loginBtn")
    page.wait_for_timeout(900)
    return page.url.rstrip("/").endswith("/lobby")


def no_horizontal(page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def make_context(browser, width=960, height=543):
    return browser.new_context(
        viewport={"width": width, "height": height},
        device_scale_factor=2,
        has_touch=True,
        is_mobile=False,
    )


def main() -> int:
    global BASE, PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--path", default=PATH)
    ap.add_argument("--no1", default="2024001")
    ap.add_argument("--no2", default="2024002")
    ap.add_argument("--no3", default="2024003")
    args = ap.parse_args()
    BASE = args.base.rstrip("/")
    PATH = args.path if args.path.endswith("/") else args.path + "/"
    OUT.mkdir(parents=True, exist_ok=True)
    for f in OUT.glob("*.png"):
        f.unlink()
    console_errors: list[str] = []

    # admin session for settings (maintenance overlay test)
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    admin_ok = False
    csrf = ""
    try:
        opener.open(
            urllib.request.Request(
                BASE + PATH + "admin/login/",
                data=b"username=admin&password=admin123",
                method="POST",
            )
        )
        html = opener.open(BASE + PATH + "admin/").read().decode()
        m = re.search(r'ADMIN_CSRF = "([^"]+)"', html)
        csrf = m.group(1) if m else ""
        admin_ok = bool(csrf)
    except Exception:
        admin_ok = False

    def set_setting(data: dict) -> None:
        if not admin_ok:
            return
        req = urllib.request.Request(
            BASE + PATH + "admin/api/settings",
            data=json.dumps(data).encode(),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        opener.open(req).read()

    # Make the test deterministic even if the DB was created with defaults.
    if admin_ok:
        set_setting({"question_time": "5", "pk_questions": "2", "maintenance": "0", "battle_start": "0", "battle_end": "0"})

    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx_a = make_context(browser)
        A = ctx_a.new_page()
        ctx_b = make_context(browser)
        B = ctx_b.new_page()
        ctx_c = make_context(browser)
        C = ctx_c.new_page()
        for page in (A, B, C):
            page.on("pageerror", lambda e: console_errors.append(str(e)))
            def _on_console(m):
                if m.type != "error":
                    return
                # The login page probes /api/state when a WebView has no
                # localStorage; a 401 there is expected and handled by the UI.
                if "Failed to load resource" in m.text and "401" in m.text:
                    return
                console_errors.append(m.text)

            page.on("console", _on_console)

        # ---------------------------------------------------------- login / layout
        check("DPR is 2", A.evaluate("window.devicePixelRatio") == 2,
              str(A.evaluate("window.devicePixelRatio")))
        A.goto(BASE + PATH, wait_until="networkidle")
        A.evaluate("window.APP && window.APP.clearToken()")
        A.reload(wait_until="networkidle")
        info = A.evaluate(
            """() => ({
                sw: document.documentElement.scrollWidth,
                sh: document.documentElement.scrollHeight,
                w: innerWidth, h: innerHeight,
                card: document.querySelector('.login-card').getBoundingClientRect().height,
                btn: document.querySelector('#loginBtn').getBoundingClientRect().height
            })"""
        )
        check("login viewport is 960x543", info["w"] == 960 and info["h"] == 543,
              json.dumps(info, ensure_ascii=False))
        check("login has no horizontal scroll", info["sw"] <= 960, str(info["sw"]))
        check("login button is touch sized", info["btn"] >= 44, str(info["btn"]))
        A.screenshot(path=str(OUT / "01_login.png"))
        A.tap("#studentNo")
        A.wait_for_timeout(250)
        pad = A.evaluate(
            """() => { const r=document.querySelector('#keypad').getBoundingClientRect();
                     return {h:r.height, bottom:r.bottom, top:r.top}; }"""
        )
        check("numeric keypad opens", pad["h"] > 200 and pad["bottom"] <= 544,
              json.dumps(pad))
        A.screenshot(path=str(OUT / "02_keypad.png"))

        ok_a = login(A, args.no1)
        ok_b = login(B, args.no2)
        check("student A logged in", ok_a)
        check("student B logged in", ok_b)
        A.wait_for_timeout(600)
        info = A.evaluate(
            """() => ({sw: document.documentElement.scrollWidth, w: innerWidth,
                     cards: [...document.querySelectorAll('.mode-card')].map(c => {
                       const r=c.getBoundingClientRect(); return {w:r.width,h:r.height};
                     })})"""
        )
        check("lobby has no horizontal scroll", info["sw"] <= 960, str(info["sw"]))
        check("three mode cards with large tap targets", len(info["cards"]) == 3 and all(
            c["w"] >= 200 and c["h"] >= 100 for c in info["cards"]),
            json.dumps(info["cards"]))
        check("leaderboard rendered", A.locator("#leaderboard .lb-row").count() >= 1)
        hover_count = A.evaluate(
            """() => {
              let n = 0;
              for (const sheet of document.styleSheets) {
                try {
                  for (const rule of sheet.cssRules) {
                    if (rule.selectorText && rule.selectorText.includes(':hover')) n++;
                  }
                } catch (e) {}
              }
              return n;
            }"""
        )
        check("no :hover CSS rules (touch only)", hover_count == 0, str(hover_count))
        title_count = A.evaluate("document.querySelectorAll('[title]').length")
        check("no title tooltip attributes", title_count == 0, str(title_count))
        A.screenshot(path=str(OUT / "03_lobby.png"), full_page=True)

        # ---------------------------------------------------------- training
        A.tap("#modeTraining")
        A.wait_for_selector("#modal", state="visible", timeout=5000)
        hall = A.evaluate("document.querySelector('#modal').innerText")
        check("training hall shows stats", "训练营" in hall and "开始训练" in hall,
              hall[:60].replace("\n", " | "))
        A.screenshot(path=str(OUT / "03b_training_hall.png"))
        A.tap("#modal .modal-actions .btn.primary")
        A.wait_for_url("**/room/?code=**", timeout=10000)
        A.wait_for_selector("#options .option", timeout=15000)
        A.wait_for_timeout(400)
        info = A.evaluate(
            """() => {
              const q=s=>{const r=document.querySelector(s).getBoundingClientRect();
                return {w:r.width,h:r.height,y:r.y,b:r.bottom}};
              return {sw: document.documentElement.scrollWidth,
                side: q('#sideMe').w, q: q('.question-card').w,
                opts: [...document.querySelectorAll('.option')].map(o => {
                  const r=o.getBoundingClientRect(); return {w:r.width,h:r.height};})};
            }"""
        )
        check("battle has no horizontal scroll", info["sw"] <= 960, str(info["sw"]))
        check("options are touch sized", all(o["w"] >= 100 and o["h"] >= 44 for o in info["opts"]),
              json.dumps(info["opts"]))
        A.screenshot(path=str(OUT / "04_training_answer.png"))
        A.tap("#options .option:nth-child(1)")
        A.wait_for_timeout(250)
        locked = A.evaluate(
            "[...document.querySelectorAll('.option')].every(o => o.disabled)")
        check("answer locks all options", locked)
        A.wait_for_selector("#options .option.correct", timeout=10000)
        A.wait_for_timeout(200)
        A.screenshot(path=str(OUT / "05_training_reveal.png"))

        # ---------------------------------------------------------- PK
        # leave training room without losing it (back to lobby pauses solo)
        A.tap("#backBtn")
        A.wait_for_selector("#modal", state="visible", timeout=5000)
        A.tap("#modal .modal-actions .btn.primary")
        A.wait_for_url("**/lobby/", timeout=10000)
        A.wait_for_timeout(700)
        A.tap("#modeRandom")
        A.wait_for_timeout(200)
        B.tap("#modeRandom")
        A.wait_for_url("**/room/?code=**", timeout=10000)
        B.wait_for_url("**/room/?code=**", timeout=10000)
        code_a = A.url.split("code=")[1]
        code_b = B.url.split("code=")[1]
        check("two clients share one room", code_a == code_b and bool(code_a), code_a)
        A.wait_for_selector("#options .option", timeout=10000)
        A.wait_for_timeout(300)
        A.tap("#options .option:nth-child(1)")
        B.tap("#options .option:nth-child(2)")
        A.wait_for_selector("#options .option.correct", timeout=10000)
        A.screenshot(path=str(OUT / "06_pk_reveal.png"))

        # reload during the battle -> reconnect
        A.reload(wait_until="networkidle")
        A.wait_for_timeout(900)
        check("reconnect keeps the room", A.url.split("code=")[1] == code_a)
        # wait for question 2 and finish the 2-question battle
        A.wait_for_function(
            "document.querySelector('#qNo').innerText.indexOf('第 2 题') >= 0 && "
            "document.querySelector('#options .option') && "
            "document.querySelector('#options .option').tagName === 'BUTTON' && "
            "!document.querySelector('#options .option').disabled",
            timeout=25000,
        )
        A.wait_for_timeout(300)
        A.tap("#options .option:nth-child(3)")
        B.tap("#options .option:nth-child(1)")
        A.wait_for_selector("#resultScreen", state="visible", timeout=30000)
        result_title = A.evaluate("document.querySelector('.result-title').innerText")
        check("result screen shown", bool(result_title), result_title)
        A.screenshot(path=str(OUT / "07_result.png"))
        # rematch both
        A.tap("#rematchBtn")
        A.wait_for_timeout(300)
        B.wait_for_selector("#rematchBtn", state="visible", timeout=8000)
        B.tap("#rematchBtn")
        A.wait_for_function(
            f"location.href.split('code=')[1] !== '{code_a}'", timeout=10000)
        check("rematch opens a new room", A.url.split("code=")[1] != code_a, A.url)

        # ---------------------------------------------------------- invalid room
        ctx_c2 = make_context(browser)
        D = ctx_c2.new_page()
        D.on("pageerror", lambda e: console_errors.append(str(e)))
        login(D, args.no3)
        D.goto(BASE + PATH + "room/?code=" + code_a, wait_until="networkidle")
        D.wait_for_selector("#modal", state="visible", timeout=8000)
        title = D.evaluate("document.querySelector('#modal h2').innerText")
        check("third student cannot join a full room", "进不了房间" in title, title)
        D.tap("#modal .modal-actions .btn.primary")
        D.wait_for_url("**/lobby/", timeout=8000)

        # ---------------------------------------------------------- backpack AI + appeal
        # leave the rematch room (forfeit) so the lobby does not auto-redirect
        A.tap("#backBtn")
        A.wait_for_selector("#modal", state="visible", timeout=5000)
        A.tap("#modal .modal-actions .btn.primary")
        A.wait_for_url("**/lobby/", timeout=10000)
        A.wait_for_timeout(800)
        A.tap("#backpackBtn")
        A.wait_for_selector("#drawer", state="visible", timeout=8000)
        A.wait_for_timeout(500)
        items = A.locator(".backpack-item").count()
        check("backpack shows wrong questions", items >= 1, str(items))
        if items:
            A.locator(".backpack-item [data-ai]").first.tap()
            A.wait_for_timeout(200)
            qid = A.evaluate(
                "document.querySelector('.backpack-item [data-ai]').dataset.ai")
            A.fill("#ai-input-" + qid, "为什么错？")
            A.tap("#ai-send-" + qid)
            A.wait_for_selector(".ai-bubble.a", timeout=6000)
            answer = A.evaluate("document.querySelector('.ai-bubble.a').innerText")
            check("backpack AI answers", "正确答案" in answer, answer[:60])
            A.screenshot(path=str(OUT / "08_backpack.png"))
            A.locator(".backpack-item [data-appeal]:not([disabled])").first.tap()
            A.wait_for_selector("#modal", state="visible", timeout=5000)
            A.fill("#appealText", "这题选项有歧义，请老师核对。")
            A.tap("#modal .modal-actions .btn.primary")
            A.wait_for_timeout(700)
            check("appeal submitted", "已提交申诉" in A.evaluate(
                "document.querySelector('#toast').innerText"), A.evaluate(
                "document.querySelector('#toast').innerText"))
        A.tap("#drawerClose")

        # ---------------------------------------------------------- maintenance overlay
        set_setting({"maintenance": "1"})
        D.goto(BASE + PATH + "lobby/", wait_until="networkidle")
        D.wait_for_timeout(1200)
        vis = D.evaluate("!document.querySelector('#overlay').hidden")
        check("maintenance overlay visible", vis)
        D.screenshot(path=str(OUT / "09_maintenance.png"))
        set_setting({"maintenance": "0"})

        # close the rematch room cleanly
        A.goto(BASE + PATH + "lobby/", wait_until="networkidle")
        A.wait_for_timeout(500)

        for ctx in (ctx_a, ctx_b, ctx_c, ctx_c2):
            ctx.close()
        browser.close()

    report = {
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base": BASE,
        "path": PATH,
        "viewport": {"width": 960, "height": 543, "dpr": 2, "touch": True},
        "checks": CHECKS,
        "passed": sum(1 for c in CHECKS if c["ok"]),
        "failed": sum(1 for c in CHECKS if not c["ok"]),
        "console_errors": console_errors[:50],
    }
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(f"browser test: {report['passed']} passed, {report['failed']} failed")
    print("report:", OUT / "report.json")
    print("console errors:", len(console_errors))
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
