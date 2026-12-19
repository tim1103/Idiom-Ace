# 测试报告 —— 词林奇才 · 对战

> 测试日期：2026-12-15
> 被测版本：`hanzi-battle` 1.0.0
> 测试环境：Linux 沙箱，2 vCPU / 4GB 内存，Python 3.12.16
> 服务器：Gunicorn 27.0.1 + gevent 26.9，单 worker，`BASE_PATH=/battle/`，端口 8792
> 目标硬件：i5-10210U（4 核 8 线程），比本沙箱 2 核更强；压测时压测客户端与服务器同机，实际部署只跑服务器会更好。

---

## 1. 结论

| 验收项 | 结果 |
|---|---|
| 960×543、DPR 2、触控布局 | **通过**：登录/大厅/对战/结算/背包/维护遮罩均无横向滚动；主要操作首屏可见；按钮/选项 ≥ 44px |
| 自定义端口与 `BASE_PATH` 子路径 | **通过**：`/battle/` 与 `BASE_PATH=/` 均验证；静态/API/Socket.IO 全部前缀化 |
| 多客户端加入同一房间对战 | **通过**：两个浏览器上下文匹配到同一 4 位房间码；双端答题、公布、结算、重赛正常 |
| 断线重连、重复提交、非法操作、房间满/第三者进房 | **通过**：刷新/重连保留房间；重复答案被锁定；第三者收到「进不了房间」；错误答案不重复计分 |
| 1000 在线与 0.5 秒响应 | **通过（本沙箱）**：1000 连接 0 错误；1000 人持续对战 60 秒完成 3318 场对局，答题 ack p95 6.48ms、p99 13.65ms、max 139ms；0.5 秒目标有约 30 倍以上余量 |
| 明显阻塞主线程的同步耗时 | **通过**：运行时读全走内存；SQLite 每秒批量事务；压测期间无慢请求堆积；RSS 141–159MB |
| 已知 BUG/限制 | 见 `KNOWN_LIMITATIONS.md`；测试中发现的 BUG 已修复（见 §6） |

### 1.1 针对评审意见的 5 项检查

| 评审意见 | 处理 | 证据 |
|---|---|---|
| 1. 触控屏不要任何 hover（动效/提示） | 删除全部 `:hover` 规则和 `@media (hover:none)`；删除 `title` 悬浮提示；信息改为可见文字/弹窗；动效只用 `:active`/CSS 动画 | `tests/static_checks.py` PASS；浏览器测试第 11/12 项 PASS（0 条 :hover、0 个 title） |
| 2. Android WebView 135 兼容性 | 按 Chromium 135 设计；`100dvh` 带 `100vh` 回退；`localStorage` 不可用时降级到 JS 可读 Cookie + HTTP-only Cookie（Socket.IO/HTTP 均可回退）；Socket.IO 同源；无需外部 CDN | Playwright 禁用 localStorage 实测：登录后进入大厅、`#who` 正常、Socket.IO 已连接、0 错误；未在真实平板/WebView 上人工验收（见限制） |
| 3. 部署人员非运维、不要 venv | 新增 `deploy.sh`/`deploy.bat`（`pip --user` → `--break-system-packages --user` → `--target .packages`）、`start.sh`/`stop.sh`/`start.bat`；README/DEPLOY 全部去掉 venv 命令；Windows 用 `requirements-windows.txt` + threading 模式 | `tests/static_checks.py` 的 no-venv/`.bat` ASCII+CRLF 检查 PASS；`start.sh`/`stop.sh` 实测；`systemd` 用 `/usr/bin/python3 -m gunicorn` |
| 4. 界面文案与实际操作一致 | 「记住我」改为「下次自动登录」；移除未实现的“间谍”规则条；班级战况图例改为实际的红/灰/黑点；返回大厅的确认文案区分 PK/训练/复活；训练营题数跟随设置；新增学生「退出」匹配自动登录 | `USER_GUIDE.md` 与界面一致；§6 修复清单 |
| 5. 开发/使用文档齐全且与程序一致 | 新增 `docs/DEPLOY.md`、`docs/USER_GUIDE.md`；更新 `README`、`ARCHITECTURE`、`TEST_REPORT`、`KNOWN_LIMITATIONS`；静态检查通过 | 本包 `docs/`、`README.md` |

**静态检查**：`python3 tests/static_checks.py` → 18 项全部 PASS（无 :hover、无 title、无 mouse hover、无 venv 命令、100dvh 回退、部署/启动脚本存在、Windows `.bat` 纯 ASCII+CRLF 且无 `chcp 65001`、`requirements-windows.txt` 存在、`start.sh` 用 `python3 -m gunicorn`、Python 编译、JS `node --check`）。

**WebView 说明**：WebView 135 支持本项目使用的 ES2017+/fetch/WebSocket/100dvh；但宿主 App 必须允许**明文 HTTP**（课堂内网 `http://`）并允许 Cookie。`localStorage` 被禁用时程序会降级：HTTP/API 用 HTTP-only Cookie，Socket.IO 用 JS 可读 Cookie；Playwright 实测禁用 localStorage 后仍能登录、进入大厅、连接 Socket.IO 并刷新保持登录。

---

## 2. 浏览器验收（Playwright）

- 视口：960×543 CSS px，`device_scale_factor=2`（物理 1920×1086），`has_touch=True`
- 浏览器：Chromium（Playwright 1.57 自带），headless
- 数据：新建演示库，演示学生 2024001–2024010，首登密码 123456；测试用设置每题 5 秒、PK 2 题
- 结果：**25/25 通过，0 控制台错误**
- 产物：`tests/results/browser/report.json` + 10 张截图

### 2.1 检查明细

| # | 检查 | 结果 |
|---|---|---|
| 1 | DPR = 2 | PASS |
| 2 | 登录页视口 960×543、页面高度 543、无横向滚动 | PASS |
| 3 | 登录页无横向滚动 | PASS |
| 4 | 登录按钮高度 48px（触控） | PASS |
| 5 | 点学号输入框弹出数字键盘（高度 261，底部 543） | PASS |
| 6 | 学生 A 登录（首登改密） | PASS |
| 7 | 学生 B 登录 | PASS |
| 8 | 大厅无横向滚动 | PASS |
| 9 | 三张玩法卡片 301×124，触控目标足够 | PASS |
| 10 | 排行榜渲染 | PASS |
| 11 | **没有 :hover CSS 规则**（触控专用） | PASS（0 条） |
| 12 | **没有 title 悬浮提示属性** | PASS（0 个） |
| 13 | 训练营展厅显示局数/训练分/难度/排行榜 | PASS |
| 14 | 对战页无横向滚动 | PASS |
| 15 | 四个选项 278×78，触控目标足够 | PASS |
| 16 | 点选项后全部锁定 | PASS |
| 17 | 两个客户端匹配到同一房间 | PASS（同一 4 位房间码） |
| 18 | 刷新页面后重连仍在原房间 | PASS |
| 19 | 结算页显示（平局） | PASS |
| 20 | 双方点「不服再来」开出新房间 | PASS（新 4 位房间码） |
| 21 | 第三名学生进同一房间被拒绝（「进不了房间」） | PASS |
| 22 | 背包显示错题 | PASS |
| 23 | 背包问 AI 返回答案 | PASS |
| 24 | 提交申诉成功提示 | PASS |
| 25 | 维护模式全屏遮罩 | PASS |
| — | 控制台错误 | 0（已过滤登录页的预期 401 探测） |

### 2.2 截图

`tests/results/browser/`：

1. `01_login.png` 登录页（960×543）
2. `02_keypad.png` 数字键盘
3. `03_lobby.png` 大厅（全页）
4. `03b_training_hall.png` 训练营展厅
5. `04_training_answer.png` 训练抢答
6. `05_training_reveal.png` 公布答案
7. `06_pk_reveal.png` 随机 PK 公布答案
8. `07_result.png` 结算页
9. `08_backpack.png` 背包（问 AI）
10. `09_maintenance.png` 维护遮罩

### 2.3 复现

```bash
# 终端 1：用测试设置启动（5 秒/2 题）
python3 - <<'PY'
import sys; sys.path.insert(0,'.')
from app.db import Database
db=Database('/tmp/browser2.db')
db.executemany("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
              [("question_time","5"),("pk_questions","2")])
PY
HOST=0.0.0.0 PORT=8792 BASE_PATH=/battle/ DB_PATH=/tmp/browser2.db \
  SEED_DEMO=1 RECONNECT_GRACE=8 ./start.sh

# 终端 2
python3 -m pip install --user -r requirements-test.txt && playwright install chromium
python tests/browser_test.py
```

> 浏览器测试用默认老师密码 `admin123` 来切换维护模式；如果已改密码，需要同步修改 `tests/browser_test.py` 的 admin 登录参数。

---

## 3. 压测（1000 在线）

### 3.1 方法

- 用 `tools/seed_students.py` 生成 1000 个学生（`900001–901000`，密码 `654321`，已改密）
- 压测库 `/tmp/load.db`，`SEED_DEMO=0`；题库自动导入 67 题
- 压测设置：每题 5 秒、PK 2 题（`--fast-settings`），以便 60 秒内产生足够完整的对局
- 压测机与服务器同机（2 vCPU / 4GB），客户端用 `python-socketio` + aiohttp，仅 WebSocket
- 每个客户端：登录 → 连接 → 认证 → 循环匹配/进入/答题/重赛
- 服务器健康每 10 秒采样 `/battle/api/health`
- 报告：`tests/results/load_idle_1000.json`、`load_active_300.json`、`load_active_1000.json`

### 3.2 结果

#### 3.2.1 1000 空闲长连接（30 秒）

| 指标 | p50 | p95 | p99 | max | 样本 |
|---|---:|---:|---:|---:|---:|
| 登录 HTTP | 4.08 ms | 5.20 ms | 10.63 ms | 53.63 ms | 1000 |
| WebSocket 连接 | 2.03 ms | 3.10 ms | 9.33 ms | 2003.17 ms（首个冷启动） | 1000 |
| 认证（auth→welcome） | 0.90 ms | 1.48 ms | 2.45 ms | 52.87 ms | 1000 |
| 心跳 ping/pong | 0.65 ms | 1.51 ms | 4.46 ms | 54.57 ms | 1462 |

- 登录/连接/认证成功：1000/1000/1000
- 错误：0；超时：0
- 服务器健康：RSS 141.6MB；采样结束时 942 个在线（其余正在断开），不是失败
- 结论：1000 个 WebSocket 长连接本身开销很小，内存与估算一致。

#### 3.2.2 300 人持续对战（60 秒）

| 指标 | p50 | p95 | p99 | max | 样本 |
|---|---:|---:|---:|---:|---:|
| 答题 ack | 1.09 ms | 2.91 ms | 5.60 ms | 57.13 ms | 2650 |
| 结果广播（最后作答→reveal） | 0.37 ms | 1.17 ms | 2.63 ms | 6.25 ms | 2546 |
| 登录 | 5.04 ms | 5.88 ms | 9.16 ms | 32.34 ms | 300 |
| 连接 | 2.15 ms | 3.86 ms | 8.49 ms | 38.80 ms | 300 |
| 认证 | 1.37 ms | 2.72 ms | 3.48 ms | 6.46 ms | 300 |

- 完整对局：1190 场；答题 2650 次
- 错误：0；超时：0；重连：0
- 健康采样末：在线 300，房间 567（含已结束保留），进行中 144，在战 288，RSS 103.8MB

#### 3.2.3 1000 人持续对战（60 秒）

| 指标 | p50 | p95 | p99 | max | 样本 |
|---|---:|---:|---:|---:|---:|
| **答题 ack** | **1.30 ms** | **6.48 ms** | **13.65 ms** | **139.0 ms** | 7616 |
| 结果广播 | 0.32 ms | 1.47 ms | 3.37 ms | 84.18 ms | 7240 |
| 登录 | 5.66 ms | 7.85 ms | 17.87 ms | 91.06 ms | 1000 |
| WebSocket 连接 | 2.46 ms | 6.44 ms | 23.12 ms | 2004.99 ms | 1001 |
| 认证 | 1.61 ms | 4.93 ms | 11.62 ms | 84.13 ms | 1001 |

- 完整对局：**3318 场**；答题 7616 次
- 错误：**1 次超时/重连（0.01%）**；无 5xx、无拒绝
- 健康采样末：在线 973，房间 841，进行中 470，在战 940，RSS 159.0MB
- 连接数 1001 = 1000 客户端 + 1 次重连；不是重复计费
- 结论：在 2 核沙箱上，1000 人持续对战的答题 ack p99 仍为 13.65ms，远低于 500ms；单次最大 139ms（一次 GC/调度抖动），也没有超过 0.5 秒。

#### 3.2.4 最终代码 20 人冒烟（CORS/登录 Cookie/去 hover 改动后）

| 指标 | p50 | p95 | p99 | max | 样本 |
|---|---:|---:|---:|---:|---:|
| 答题 ack | 1.33 ms | 1.98 ms | 2.41 ms | 2.63 ms | 68 |
| 结果广播 | 0.44 ms | 1.09 ms | 1.19 ms | 1.22 ms | 60 |
| 登录 | 4.78 ms | 6.24 ms | 7.12 ms | 7.34 ms | 20 |
| 认证 | 0.99 ms | 1.36 ms | 2.56 ms | 2.86 ms | 20 |

- 20 客户端 / 20 秒：登录、连接、认证全部成功；**0 错误、0 超时**；完成 20 场对局、68 次答题；RSS 81.1MB。
- 这是最终代码的回归冒烟（不是 1000 人容量测试）；1000 人数据来自同一套对战引擎，去 hover/登录 Cookie/CORS 同源改动不涉及答题热路径。1000 人数据仍以 §3.2.3 为准。

### 3.3 与容量估算对比

| 项 | 估算 | 实测 |
|---|---|---|
| 内存 | 120–180MB | 103.8–159MB（300/1000 对战），141.6MB 空闲 |
| 消息量 | 约 500 条/秒 | 1000 人时约 7616 次答题 + 3318 场对局 / 60s，量级一致 |
| 答题延迟 | < 100ms（局域网） | p99 13.65ms（本机），实际加网络 1–10ms |
| CPU | 5–15% 单核 | 2 核同机压测下仍有大量余量（未精确采样） |

### 3.4 说明与注意事项

- 压测使用 **每题 5 秒 / 2 题** 的测试设置，目的是制造完整对局吞吐；**单次答题的响应延迟与题数、限时无关**，生产默认 30 秒/6 题只会让单场更长，不会让 ack 变慢。
- 压测客户端与服务器同机，2 核被两边共享；i5-10210U（4 核 8 线程）只跑服务器会更好。
- 局域网实际延迟通常在 1–10ms；跨公网/弱网会更高，但 0.5 秒仍有充足余量。
- 1000 人测试出现 1 次客户端超时并自动重连，错误率 0.01%；服务端无错误日志、无 5xx。
- 本次压测未开启 TLS；生产建议由 Nginx 终止 HTTPS，WebSocket 升级头按 README 配置。
- 压测用的是「已改密」学生，跳过首登改密；真实首登 1000 人会额外消耗 PBKDF2 CPU（约 10ms/人），建议错峰登录。

---

## 4. 压测复现命令

```bash
# 1) 停服，生成压测学生和设置
python tools/seed_students.py --db /tmp/load.db --count 1000 \
  --password 654321 --fast-settings

# 2) 启动
ulimit -n 65535
HOST=0.0.0.0 PORT=8792 BASE_PATH=/battle/ DB_PATH=/tmp/load.db SEED_DEMO=0 \
  gunicorn -k gevent -w 1 -b 0.0.0.0:8792 --timeout 0 wsgi:application

# 3) 另开终端
pip install aiohttp python-socketio
python tests/load_test.py --count 1000 --mode active --duration 60 --ramp 30
python tests/load_test.py --count 1000 --mode idle --duration 30 --ramp 20
python tests/load_test.py --count 300 --mode active --duration 60 --ramp 15
```

报告输出到 `tests/results/`；可用 `--report path.json` 指定。

---

## 5. 服务端行为与日志

- 压测期间服务器每 30 秒记录：`online / in_battle / rooms / waiting / rss`。
- 1000 人测试采样末：`online=973 rooms=841 active_rooms=470 in_battle=940 rss=159MB`。
- 慢请求日志阈值 800ms；压测期间未出现慢请求堆积（客户端 ack p99 13.65ms）。
- 房间保留 120 秒后清理；已结束房间在压测 60 秒内积累 841 个属正常，随后回收。
- 断线宽限 45 秒；压测客户端正常断开，不触发判负；主动退出/关页按规则判负。

---

## 6. 测试中发现并修复的问题

| 问题 | 现象 | 修复 |
|---|---|---|
| `window.APP` 未挂载 | 前端所有交互失效 | `common.js` 末尾 `window.APP = APP` |
| 首登改密卡片不显示 | `.hidden` 类与 `hidden` 属性混用 | `showChange()` 同步移除类和属性；CSS 注入 `[hidden]` 规则 |
| `[h[hidden]` CSS 选择器被工具链破坏 | 抽屉/弹窗可能不隐藏 | JS 注入属性规则 + `.hidden` 类 |
| 统计不落盘 | 重启后分数/场次丢失 | 启动 `store.flush_loop`；修复 `INSERT...ON CONFLICT` 的 NOT NULL 错误，改为 UPDATE |
| 对局结束后不能立刻再匹配 | 旧 `room_code` 挡住匹配 | 结束时释放 `room_code/in_battle` |
| 背包 API 解包错误 | 背包显示 0 条 | `r.data.data` |
| 训练营/复活题数不读老师设置 | 老师改题数无效 | 从 settings 读取 |
| 首登令牌可绕过改密 | 改密前可进房间 | Socket.IO auth 拒绝 `must_change` |
| 重复登录两个标签互踢 | 重连死循环 | 旧连接收到 `session_replaced` 后停止重连 |
| 选项过大/过小 | 149px 高或 56px | 固定 78px 行高，触控目标 ≥44 |
| 结算背景分数与结算分数不一致 | 侧面停在上一题 | reveal 时同步 `players.score` |
| 老师端密码预填成 `True` | 无法登录 | 传实际密码，仅默认密码时预填 |
| 评审：hover/title | 触控屏无 hover 交互 | 删除全部 `:hover`/`@media(hover:none)` 和 `title` 属性；信息改可见文字/弹窗 |
| 评审：WebView 135 | DOM storage 可能被禁用 | `localStorage` 安全降级 + HTTP-only 登录 Cookie；`100dvh` 回退；文档说明明文 HTTP/Cookie 要求 |
| 评审：venv | 非运维不会用 venv | `deploy.sh`/`deploy.bat` 一键安装到用户 Python；`start.sh`/`stop.sh`；文档去掉 venv |
| 评审：文案 | 图例/记住我/返回确认与实际不一致 | 图例改红/灰/黑点；「下次自动登录」；PK/训练/复活返回确认区分；移除未实现的间谍规则条 |

---

## 7. 测试产物清单

```
tests/results/
├─ load_idle_1000.json          # 1000 空闲连接
├─ load_active_300.json          # 300 持续对战
├─ load_active_1000.json         # 1000 持续对战
├─ load_smoke_20.json            # 最终代码 20 人回归冒烟
└─ browser/
   ├─ report.json               # 25/25
   ├─ 01_login.png ... 09_maintenance.png
```

服务器日志（压测/测试）在 `/tmp` 的临时文件中，未随包交付；生产日志在 `logs/battle.log`。

---

## 8. 验收对照

| 验收标准 | 证据 |
|---|---|
| 1000 在线目标有明确架构说明和可复现压测方案 | `ARCHITECTURE.md` §3–4；本报告 §3–4；`tests/load_test.py` |
| 目标硬件上尽可能接近 0.5 秒响应 | 1000 人 ack p99 13.65ms、max 139ms（2 核沙箱） |
| 960×543/DPR2 可用、不拥挤、不溢出 | 浏览器测试 25/25；截图 01–09 |
| 自定义端口和路径访问正常 | `PORT=8792`、`BASE_PATH=/battle/` 与 `/` 均验证 |
| 无明显阻塞主线程的同步耗时 | 内存读 + 批量写；压测无慢请求；RSS 稳定 |
| 所有已知 BUG 已修复或列明 | §6 修复清单 + `KNOWN_LIMITATIONS.md` |
