# 词林奇才（Idiom Ace）· 对战（学生在线对战 / Flask + Socket.IO）

一个面向课堂局域网的「汉字/成语」抢答对战应用：学生用 9 英寸平板登录，和同学随机 PK、进训练营和 AI 陪练、用复活模式清错题；老师用老师端管题库、学生、申诉、战报和系统设置。

- **技术栈**：Python 3.10+ / Flask 3 / Flask-SocketIO 5 / gevent / SQLite / 原生 HTML+CSS+JS
- **实时**：Socket.IO（WebSocket，自动降级 polling），支持房间、ack、断线重连、心跳
- **部署**：Gunicorn + gevent，单 worker；支持自定义 `HOST`、`PORT`、`BASE_PATH`
- **目标**：1000 名学生同时在线，操作 0.5 秒内回应；实测见《测试报告》

> 本文件回答四件事：怎么安装、怎么设置端口和路径、怎么验证 1000 在线、zip 里有什么。
> 更细的设计见 `docs/ARCHITECTURE.md`，测试数据见 `docs/TEST_REPORT.md`，限制见 `docs/KNOWN_LIMITATIONS.md`。

---

## 1. 解压和安装依赖

```bash
unzip hanzi-battle.zip -d hanzi-battle
cd hanzi-battle

# 一键安装到当前用户的 Python（不需要 venv）
./deploy.sh
# Windows：双击 deploy.bat（或 cmd 运行 deploy.bat）
```

`requirements.txt`（Linux）包含 Flask、Flask-SocketIO、python-socketio/engineio、simple-websocket、gevent、greenlet、gunicorn、zope.event/interface；Windows 的 `deploy.bat` 使用 `requirements-windows.txt`（不含 gevent/gunicorn），并在 `run.py` 下自动使用 threading 模式。前端 Socket.IO 客户端已放在 `app/static/vendor/socket.io.min.js`，**不需要 CDN，也不需要 Node 构建**。

`deploy.sh` 会依次尝试 `pip install --user`、`--break-system-packages --user`、`--target .packages`，兼容 Ubuntu/Debian 的“externally managed”限制；不会创建 venv。若系统没有 pip，按脚本提示安装 `python3-pip`。

安装完成后启动：

```bash
./start.sh            # 后台启动，打印访问地址；停止用 ./stop.sh
./start.sh --foreground  # 前台调试，Ctrl+C 停止
```

Windows 用 `deploy.bat` + `start.bat`（`start.bat` 运行 `python run.py`，Windows 自动 threading 模式；1000 人目标请用 Linux）。`.bat` 为纯 ASCII + CRLF，不要另存为 UTF-8/GBK。

---

## 2. 设置端口和路径

所有配置都能用环境变量或 JSON 配置文件设置。示例：

```bash
PORT=8792 BASE_PATH=/battle/ ./start.sh
```

然后访问：

- 学生端：`http://192.168.174.50:8792/battle/`
- 老师端：`http://192.168.174.50:8792/battle/admin/login/`
- 健康检查：`http://192.168.174.50:8792/battle/api/health`

`BASE_PATH` 会自动规范化：`/battle`、`battle/`、`/battle/` 都会变成 `/battle/`；根路径用 `BASE_PATH=/`。静态资源、API、Socket.IO 全部自动带前缀，**代码里没有写死根路径**。

### 2.1 常用配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `HOST` | `0.0.0.0` | 监听地址 |
| `PORT` | `8792` | 监听端口 |
| `BASE_PATH` | `/battle/` | 基础路径，必须以 `/` 结尾（自动补） |
| `SECRET_KEY` | 每次启动随机 | **生产必须设置**；学生令牌和管理员会话依赖它 |
| `ADMIN_USER` | `admin` | 老师用户名 |
| `ADMIN_PASSWORD` | `admin123` | **首次部署请修改** |
| `DB_PATH` | `data/battle.db` | SQLite 文件 |
| `QUESTION_TIME` | `30` | 每题限时（秒），老师端设置会覆盖 |
| `PK_QUESTIONS` | `6` | 随机 PK 题数 |
| `TRAINING_QUESTIONS` | `10` | 训练营/复活题数 |
| `RECONNECT_GRACE` | `45` | 掉线重连宽限（秒） |
| `MAX_CONNECTIONS` | `1500` | 最大同时连接 |
| `SLOW_REQUEST_MS` | `800` | 慢请求日志阈值 |
| `LOGIN_RATE_PER_MIN` | `20` | 登录限流（学号+IP） |
| `ANSWER_RATE_MS` | `200` | 答题节流 |
| `LOG_LEVEL` | `INFO` | 日志级别 |
| `SEED_DEMO` | `1` | 首次启动是否创建演示学生 |
| `CONFIG_FILE` | 无 | 可选 JSON 配置文件路径；不设则自动读同目录 `config.json` |

也支持 JSON：

```bash
cp config.json.example config.json
# 编辑 config.json 后直接 ./start.sh
```

参考 `config.env.example` 和 `config.json.example`。**注意**：老师端「系统设置」里保存的每题限时/题数会写进 SQLite，并覆盖环境变量默认值；环境变量只在第一次启动/无设置时生效。

### 2.2 启动方式

生产（Linux，推荐）：

```bash
# 已在项目目录，已运行 deploy.sh
PORT=8792 BASE_PATH=/battle/ ./start.sh          # 后台；停止 ./stop.sh
PORT=8792 BASE_PATH=/battle/ ./start.sh --foreground  # 前台调试
```

`start.sh` 会自动 `ulimit -n 65535`，并用 `python3 -m gunicorn -k gevent -w 1 ...`。**必须单 worker**：进行中的房间在进程内存里；多 worker 需要外置 Redis + sticky session，本项目按 1000 人单机设计，见限制。

Windows：`deploy.bat` 安装依赖，`start.bat` 启动（threading 模式；1000 人请用 Linux）。

### 2.3 默认账号

- 老师端：`admin` / `admin123`（请立即修改，见下文）
- 演示学生：`2024001`–`2024010`，初始密码 `123456`；首次登录会强制改成至少 6 位数字的新密码。
- 题库：首次启动自动导入 67 道成语/名句/读音题。

---

## 3. 如何验证 1000 在线目标

### 3.1 准备压测数据

```bash
# 1) 停掉服务器，创建一个压测库并生成 1000 个学生（密码 654321，已改密，不会触发首登改密）
python tools/seed_students.py --db /tmp/load.db --count 1000 \
  --password 654321 --fast-settings

# 2) 启动（SEED_DEMO=0 避免演示学生；仍会导入题库）
ulimit -n 65535
HOST=0.0.0.0 PORT=8792 BASE_PATH=/battle/ DB_PATH=/tmp/load.db SEED_DEMO=0 \
  gunicorn -k gevent -w 1 -b 0.0.0.0:8792 --timeout 0 wsgi:application
```

`--fast-settings` 把每题限时设为 5 秒、PK 题数设为 2，便于在 1 分钟内产生足够多的完整对局；**单次操作的响应延迟与题数无关**。生产默认是 30 秒/6 题。

### 3.2 压测

另开一个终端：

```bash
pip install aiohttp python-socketio
# 1000 个连接，持续 60 秒，自动匹配、答题、重赛
python tests/load_test.py --count 1000 --mode active --duration 60 --ramp 30

# 也可以只测连接和心跳（1000 个长连接）
python tests/load_test.py --count 1000 --mode idle --duration 30 --ramp 20
```

脚本会输出 p50/p95/p99、错误数、每 10 秒的服务器健康数据，并写 JSON 到 `tests/results/`。

### 3.3 实测结果（本沙箱 2 核 4GB，客户端和服务器同机）

| 场景 | 关键结果 |
|---|---|
| 1000 空闲长连接 | 1000 登录/连接/认证成功，0 错误；登录 p95 5.2ms、连接 p95 3.1ms、认证 p95 1.48ms、心跳 p95 1.51ms；RSS 141.6MB |
| 300 人持续对战 60s | 1190 场完整对局，0 错误/0 超时；答题 ack p95 2.91ms / p99 5.6ms；结果广播 p95 1.17ms；RSS 103.8MB |
| **1000 人持续对战 60s** | **3318 场完整对局，1 次超时/重连（0.01%）；答题 ack p95 6.48ms / p99 13.65ms / max 139ms；结果 p95 1.47ms / p99 3.37ms；RSS 159MB** |

目标硬件 i5-10210U 是 4 核 8 线程，比测试沙箱的 2 核强；压测时客户端和服务器共用 2 核，真实部署只跑服务器会更好。**0.5 秒目标有 30 倍以上余量**（局域网实际延迟通常在 1–10ms 量级）。完整表格和复现命令见 `docs/TEST_REPORT.md`。

### 3.4 浏览器验收

```bash
python3 -m pip install --user -r requirements-test.txt
playwright install chromium

# 用一个新库启动演示数据（测试用 5 秒/2 题的设置）
DB_PATH=/tmp/browser.db SEED_DEMO=1 PORT=8792 BASE_PATH=/battle/ python run.py
python tests/browser_test.py
```

测试覆盖 960×543 / DPR 2 / 触控下的登录、数字键盘、大厅、训练营、双端 PK、断线重连、结算、重赛、第三人进房被拒、背包问 AI、申诉、维护遮罩，以及 no :hover / no title 的触控检查。最近一次结果：**25/25 通过，0 控制台错误**，截图和 `report.json` 在 `tests/results/browser/`。

---

## 4. 并发架构（摘要）

```
1000 平板 ── HTTP ──▶ gunicorn(1 worker, gevent) ── Flask 短请求
          ── WS ────▶ Socket.IO 中间件 ── 每连接一个 greenlet
                                  ├─ 内存状态（16 分片房间锁）
                                  ├─ 后台 greenlet（计时/匹配/清理/统计）
                                  └─ 批量写盘（1 秒一个事务）→ SQLite WAL
```

- **为什么单进程 gevent**：1000 连接对应 1000 个 greenlet，而不是 1000 个 OS 线程；内存和切换开销小。房间/学生/题库全部在内存，SQLite 只做持久化。
- **为什么 Socket.IO**：自带房间、ack、心跳、自动重连、polling 降级；比裸 WebSocket 省大量重连/背压代码。
- **为什么 SQLite**：零运维；读全走内存，写批量落盘；1000 人规模单机足够。代价是不能多 worker/多机（见限制）。
- **分片锁**：房间按 code 分 16 片，匹配队列独立锁；状态变更在房间锁内，广播在锁外。
- **消息精简**：抢答只发题干/选项/剩余时间；公布只发答案/结果/增量；全量快照只在进入/重连/30 秒兜底同步时发。
- **限流/幂等**：答题 200ms 节流、nonce 去重、题级幂等；登录 20 次/分钟/学号；AI 10 次/分钟 + 每题 3 次。
- **慢连接**：Socket.IO ping 25s/20s 超时；消息体上限 200KB；每题广播次数固定，不随人数增长。
- **清理**：已结束房间保留 120 秒供结算/重连，之后回收；空房/未进入 120 秒回收；匹配 120 秒超时。
- **重连**：45 秒宽限，期间对手看到「掉线，等待重连」；超时判负。主动退出立即判负。复活/训练回大厅会保留可继续的房间。
- **背压/广播**：战报横幅服务端 3.8 秒发一条，避免 1000 人被战报刷屏；大厅 8 秒一次兜底轮询，同时有 socket 推送。

容量估算：1000 连接 + 500 房间 + 学生/错题/题库 ≈ **120–180MB**，消息约 500 条/秒，CPU 约 5–15% 单核；实测 RSS 141–159MB，与估算一致。

---

## 5. 功能对照（学生端 / 老师端）

### 学生端

| 原体验清单 | 实现 |
|---|---|
| 登录、记住我、数字键盘 | `login.html` + 自定义 3×4 数字键盘；记住我保存令牌（不保存明文密码），下次自动登录 |
| 首次登录改密、改密码 | 至少 6 位数字、不得与旧密码相同；大厅「改密码」弹窗 |
| 大厅、活动名、头像班级 | `lobby.html`；活动名来自老师端设置 |
| 随机 PK / 班级混战 | 自动匹配，1v1；老师开班级混战后卡片变「进入班级混战」 |
| 复活模式 | 只练自己的错题；同一题两次答对掌握并移出，+5×系数；可中断继续 |
| 新手训练营 | 训练营展厅（局数/训练分/排行榜/AI 难度）→ 开始训练；AI 随局数变强 |
| 错题背包 | 最多 50 道，显示你选的/正确答案/错几次/连对进度/详解/来源；问 AI、申诉 |
| 问 AI | 公布答案时答错可问；背包可问；每题最多 3 次；本地规则回答，不上外网 |
| 题目申诉 | 题目先下架（状态 appealing），老师认同/驳回后回库 |
| 排行榜 | 前 5，总分 = 训练分 + 对战分 − 未掌握错题×系数 + 消除分；显示练X·打Y、星 |
| 挑战学霸 | 正在等待的同学可挑战；同一同学每天 1 次，每天最多 10 人（内存计数，重启清零） |
| 班级战况 | 每班人数/在战/今日胜负；班级荣誉条 |
| 战报横幅 | 结构化战报，按「我方/对方」渲染，3.8 秒一条、显示 3.2 秒 |
| 招募令 | 老师设开战/结束时间且 ≥2 班时弹出，显示时辰；「已知晓」本场不再弹 |
| 维护/结束遮罩 | 全屏「系统正在更新」「本次战役结束」，含今日战绩 |
| 对局页 | 题号/进度/倒计时/双方面板/能量条/状态；答题锁定；答对答错动画（🍗/🔪）与题卡抖动 |
| 公布答案/倒计时 | 4 秒公布 + 3→2→1；解析、你选了、问 AI |
| 结算/重赛 | 胜负/平局、总分、每题圆点；「不服再来」双方投票，新房 800ms 进入 |
| 断线续战/自动重连 | Socket.IO 自动重连 + `enter_room` 快照；45 秒宽限 |
| 转屏/切回/网络恢复 | visibilitychange / online / 30 秒兜底同步 |
| 彩蛋 URL | `?no=&pwd=&auto=1&room=&token=` |
| 不锁竖屏/横竖屏 | 响应式布局；960×543 目标视口无横向滚动 |

### 老师端（`/battle/admin/`）

① 数据概览、② 对战监控、③ 题库管理（新增/编辑/删除/批量导入/搜索）、④ 学生管理（新增/编辑/重置密码/删除/星）、⑤ 申诉处理（认同/驳回）、⑥ AI 问答记录（最近 200）、⑦ 战报管理（发布/删除，实时横幅）、⑧ 系统设置（活动名/限时/开战结束/班级/升困难局数/班级混战/维护/访问口令/题数）。管理员会话基于 `SECRET_KEY`，重启后是否保留取决于是否设置了固定密钥。

---

## 6. 部署与运维

### 6.1 systemd 示例

```ini
[Unit]
Description=Hanzi Battle (Flask + Socket.IO)
After=network.target

[Service]
WorkingDirectory=/opt/hanzi-battle
Environment="PORT=8792" "BASE_PATH=/battle/" "SECRET_KEY=change-me" "ADMIN_PASSWORD=change-me"
LimitNOFILE=65535
ExecStart=/usr/bin/python3 -m gunicorn -k gevent -w 1 -b 0.0.0.0:8792 --timeout 0 wsgi:application
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

### 6.2 Nginx 反向代理（WebSocket）

```nginx
location /battle/ {
    proxy_pass http://127.0.0.1:8792;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_read_timeout 300s;
}
```

Socket.IO 路径是 `/battle/socket.io/`，不要额外改写。

### 6.3 日志/监控

- 应用日志：`logs/battle.log`（轮转 5MB×3）；gunicorn 错误日志到 stderr。
- 每 30 秒记录：在线数、在战数、房间数、RSS；慢请求（默认 >800ms）单独 warning。
- 健康检查：`GET {BASE_PATH}api/health` 返回在线/连接/房间/队列/内存/版本。
- 备份：停服后复制 `data/battle.db`；或 `sqlite3 data/battle.db ".backup backup.db"`。SQLite WAL 模式；写盘最多丢失最后约 1 秒的统计，题目/学生/设置等基础数据是即时写入的。

---

## 7. 设计决策（为什么这样做）

1. **1v1、房间码 4 位**：课堂场景两人抢答，规则和结算最直观；重赛自动开新房。
2. **PK 计分口径**：先答对 +10；答错自己 −5、对手 +5；两人都答对只看先后。若一方先答对、另一方答错，会出现 +15/−5（错题惩罚转移给对手），这是对原文「答错自己−5、对方+5」的独立结算口径，README 和规则卡已写明。
3. **训练/复活**：训练每首次掌握一题 +5（同题去重）；复活只练错题，题池循环出现，同一题两次答对即掌握；答错清零。复活回大厅会保留房间，可继续。
4. **AI 问答**：本地规则 + 题库解析，离线可用，不是大模型；按关键词给「为什么错/意思/记忆技巧」三种模板。
5. **单进程**：1000 人单机足够；不做 Redis/多 worker，降低课堂部署门槛。代价是重启丢失进行中的对局（学生/题库/设置保留）。
6. **写盘**：内存权威状态 + 每秒批量事务；读不碰 SQLite，避免 gevent 事件循环被磁盘阻塞。
7. **前端零构建/零 CDN**：原生 JS + 本地 Socket.IO 客户端，课堂断网也能用；系统字体。
8. **管理端**：一个侧栏 + 8 个分区，fetch + 表格/弹窗；手机/平板也能用，但主要给老师笔记本。
9. **安全**：密码 PBKDF2-SHA256 20k；学生令牌 itsdangerous 签名（含 token_ver，改密后旧令牌失效）；管理员 CSRF；API 不返回密码哈希。
10. **BASE_PATH**：蓝图前缀 + 蓝图静态路由 + Socket.IO path；不假设根路径。

---

## 8. 已知限制

见 `docs/KNOWN_LIMITATIONS.md`。要点：

- 单进程单机，不能多 worker/多机；重启丢失进行中的对局。
- 仅 1v1；「退出后其他人继续」不适用（没有多人房）。
- 「班级 PK 的间谍」未实现（规则卡已移除该条，见已知限制）。
- AI 是本地规则回答，不是大模型；每题 3 次，计数在内存，重启清零。
- 挑战每日次数、AI 次数在内存；重启清零。
- 未设置 `SECRET_KEY` 时重启后学生令牌/管理员会话失效。
- 掉线宽限 45 秒；关闭页面最终会判负。
- 无 TLS，需 Nginx/学校网关终止 HTTPS。
- 压测在 2 核沙箱完成，客户端与服务器同机；实际硬件/网络会不同。

---

## 9. 交付包内容

```
hanzi-battle/
├─ README.md                     ← 本文件
├─ requirements.txt              ← Linux 运行依赖
├─ requirements-windows.txt      ← Windows 运行依赖（无 gevent/gunicorn）
├─ requirements-test.txt         ← 压测/浏览器测试依赖
├─ deploy.sh / deploy.bat       ← 一键部署（不使用 venv）
├─ start.sh / stop.sh            ← 一键启动/停止（Linux）
├─ start.bat                    ← Windows 开发启动
├─ run.py                       ← 开发启动（gevent pywsgi）
├─ wsgi.py                      ← gunicorn 入口
├─ config.env.example           ← 环境变量示例
├─ config.json.example          ← JSON 配置示例
├─ app/
│  ├─ __init__.py               ← 应用工厂 / 日志 / 蓝图 / SocketIO
│  ├─ config.py                 ← 环境变量 + JSON 配置
│  ├─ db.py                     ← SQLite schema/迁移
│  ├─ store.py                  ← 内存状态/排行榜/错题/统计/批量落盘
│  ├─ battle.py                 ← 分片房间/匹配/对战状态机/清理/战报
│  ├─ sockets.py                ← Socket.IO 事件
│  ├─ routes.py                 ← 学生页面/API/限流/令牌
│  ├─ admin.py                  ← 老师端页面/API
│  ├─ seed.py                   ← 67 道题库/演示学生/默认设置
│  ├─ ai.py                     ← 本地 AI 回答
│  ├─ templates/                ← 登录/大厅/对战/老师端
│  └─ static/                   ← CSS/JS/本地 socket.io 客户端
├─ docs/
│  ├─ ARCHITECTURE.md           ← 架构/容量/风险
│  ├─ DEPLOY.md                 ← 非运维一键部署/WebView/反代/备份
│  ├─ USER_GUIDE.md             ← 学生/老师使用说明
│  ├─ TEST_REPORT.md            ← 浏览器 + 压测报告
│  └─ KNOWN_LIMITATIONS.md      ← 限制清单
├─ tests/
│  ├─ load_test.py              ← 1000 连接压测
│  ├─ browser_test.py           ← Playwright 验收（25 项）
│  ├─ static_checks.py          ← no-hover/no-title/no-venv/脚本检查
│  └─ results/                  ← 压测 JSON + 浏览器截图/report.json
└─ tools/
   └─ seed_students.py          ← 生成压测学生
```

---

## 10. 常见问题

**打开 404 / 静态资源 404**：确认 `BASE_PATH` 和访问路径一致；`BASE_PATH=/battle/` 时访问 `http://host:8792/battle/`。`/battle` 也能访问（会自动补斜杠）。

**端口被占用**：换 `PORT=8793`，或在 `config.json` 里改。

**1000 人时 `Too many open files`**：用 `start.sh`（已 `ulimit -n 65535`），或 systemd 里 `LimitNOFILE=65535`。

**WebSocket 连不上**：Nginx 必须 `proxy_http_version 1.1` + `Upgrade/Connection` 头；Socket.IO 会自动降级 polling，但 WebSocket 延迟更低。

**老师端重启后要重新登录**：没有设置固定 `SECRET_KEY` 时会话每次重启失效；设置 `SECRET_KEY` 后可保留。

**学生说「还没到开战时间」**：老师端「系统设置」里开战时间/结束时间；填 `0` 表示不限。

**维护模式**：老师端打开后所有学生看到「系统正在更新」遮罩；关闭即恢复。

**日志太多**：默认只记录关键错误、慢请求和 30 秒统计；`LOG_LEVEL=WARNING` 可更安静。

---

## 11. 许可证 / 内容说明

题库为课堂练习用的成语、名句、读音常识题，解析为通用释义；不包含任何外部 API 或付费服务。代码可自由修改用于校内教学。若对外发布，请自行核对题目版权与内容准确性。
