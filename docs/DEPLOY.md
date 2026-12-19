# 部署手册（非运维人员版）

本文假设你**不是专业运维**，只需要在一台普通笔记本/小服务器上把「词林奇才 · 对战」跑起来，给课堂平板访问。全程**不使用虚拟环境**，也不需要 Docker、Node 或数据库服务。

---

## 1. 环境要求

- Linux（Ubuntu/Debian/统信/麒麟等）或 Windows 10/11
- Python **3.10+**（开发/实测 3.12）
- 能安装 pip 包（`python3 -m pip`）
- 2GB 以上磁盘；1000 人同时在线建议 4GB 内存
- 学生平板与服务器在**同一局域网**，平板能访问服务器的 IP 和端口

查看 Python：

```bash
python3 --version
python3 -m pip --version
```

如果没有 pip（Ubuntu/Debian）：

```bash
sudo apt install python3 python3-pip
```

---

## 2. 一键部署 + 一键启动

### Linux / macOS

```bash
unzip hanzi-battle.zip -d hanzi-battle
cd hanzi-battle
./deploy.sh
```

`deploy.sh` 做的事情：

1. 检查 Python 版本和 pip；
2. 用 `pip install --user` 安装 `requirements.txt` 到**当前用户的 Python**；
3. 如果系统是 Ubuntu 23.04+/Debian 12 的 “externally managed” 环境，会自动改用 `--break-system-packages --user`；
4. 如果还不行，安装到项目内 `.packages/`，启动脚本会自动设置 `PYTHONPATH`；
5. 创建 `data/` 和 `logs/`。

**不会创建虚拟环境，也不会改系统 Python 的全局包（优先用户目录）。**

启动：

```bash
./start.sh
```

它会后台启动，打印类似：

```
已启动：http://0.0.0.0:8792/battle/（PID 12345）
停止：./stop.sh
```

- 停止：`./stop.sh`
- 前台调试：`./start.sh --foreground`（Ctrl+C 停止）
- 查看日志：`logs/server.log`（gunicorn）和 `logs/battle.log`（应用）

### Windows

```bat
deploy.bat
start.bat
```

- `deploy.bat` 使用 `requirements-windows.txt`（不含 gevent/gunicorn，只装 Flask + Flask-SocketIO + simple-websocket），不会安装 Linux 专用依赖。
- `start.bat` 运行 `python run.py`；Windows 下程序自动使用 **threading** 模式（`create_app` 检测 `sys.platform == "win32"`），不依赖 gevent/gunicorn。
- **批处理文件是纯 ASCII + CRLF**，不含中文、不含 `chcp 65001`，避免 cmd 在 GBK/UTF-8 下乱码把命令拆坏。**不要用记事本把 .bat 另存为 UTF-8/GBK**；中文说明看本文。
- Windows 的 threading 模式只适合小班/几十人；**1000 人目标请在 Linux 上用 gevent + gunicorn**。
- 如果双击 bat 一闪而过：先在 cmd 里运行，查看 `python`/pip 错误；确认安装 Python 时勾选了 “Add python.exe to PATH”。

---

## 3. 端口和路径

默认 `HOST=0.0.0.0`、`PORT=8792`、`BASE_PATH=/battle/`。

```bash
PORT=8792 BASE_PATH=/battle/ ./start.sh
```

访问：

- 学生端：`http://192.168.174.50:8792/battle/`
- 老师端：`http://192.168.174.50:8792/battle/admin/login/`
- 健康检查：`http://192.168.174.50:8792/battle/api/health`

`BASE_PATH` 支持 `/battle`、`battle/`、`/battle/`，会自动补成 `/battle/`；根路径用 `BASE_PATH=/`。所有静态资源、API、Socket.IO 都会自动带前缀，不需要改代码。

### 配置方式

环境变量（推荐）或 JSON：

```bash
cp config.env.example config.env
# 编辑后：set -a; . ./config.env; set +a; ./start.sh
```

或：

```bash
cp config.json.example config.json
# 编辑 config.json，然后 ./start.sh
```

常用变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `HOST` | `0.0.0.0` | 监听地址 |
| `PORT` | `8792` | 端口 |
| `BASE_PATH` | `/battle/` | 基础路径 |
| `SECRET_KEY` | 随机 | **必须固定**，否则重启后登录失效 |
| `ADMIN_USER` / `ADMIN_PASSWORD` | `admin` / `admin123` | 老师端，**首次修改** |
| `DB_PATH` | `data/battle.db` | SQLite 文件 |
| `RECONNECT_GRACE` | `45` | 掉线重连宽限（秒） |
| `MAX_CONNECTIONS` | `1500` | 最大连接 |
| `QUESTION_TIME` / `PK_QUESTIONS` / `TRAINING_QUESTIONS` | `30` / `6` / `10` | 初始默认；老师端设置会覆盖 |

> 老师端「系统设置」保存的每题限时/题数写进 SQLite，会覆盖环境变量默认值。

---

## 4. 首次使用

1. 打开老师端，默认 `admin` / `admin123`，**立即改密码**（或在环境变量里改 `ADMIN_PASSWORD`）。
2. 老师端「学生管理」里确认学生；演示学生 `2024001–2024010`，初始密码 `123456`，首次登录强制改密。
3. 「题库管理」确认题目（首次启动自动导入 67 题）。
4. 「系统设置」按需要设置活动名、每题限时、开战/结束时间、班级、班级混战、维护模式。
5. 学生平板打开 `http://服务器IP:8792/battle/`。

---

## 5. 学生平板 / Android WebView 135 要求

学生端按 **Android WebView 135（Chromium 135）** 设计，使用了 HTML5/CSS3/ES2017+、WebSocket、`100dvh`（带 `100vh` 回退）、`fetch`、`Promise/async`、`Map/Set`、`Element.closest` 等，Chromium 135 均支持。**不要依赖 hover**：页面没有任何 `:hover` 交互/动效/提示，信息提示用可见文字或弹窗。

WebView 侧需要：

1. **允许明文 HTTP**：课堂内网是 `http://192.168.x.x:8792`。Android 9+ 默认禁止明文流量；宿主 App/MDM 需要配置 `android:usesCleartextTraffic="true"` 或 network security config 允许该 IP/端口，否则页面打不开/Socket 连不上。**这是宿主 App 配置，不是网页代码问题。**
2. **建议开启 DOM storage**：`WebSettings.setDomStorageEnabled(true)`。即使被禁用，程序也会降级：服务端在登录时同时设置 HTTP-only Cookie（HTTP/API）和 JS 可读 Cookie（Socket.IO 鉴权）；实测禁用 localStorage 后仍能登录、进入大厅、连接 Socket.IO 并刷新页面保持登录。
3. **允许 Cookie**：管理员会话和学生登录 Cookie 都需要；WebView 默认一般开启。
4. **允许 WebSocket**：Socket.IO 走 `ws://`；如果宿主只允许 HTTP 请求，Socket.IO 会自动降级 polling（流量更大，但可用）。
5. 建议锁定横屏/平板模式，视口 960×543（物理 1920×1086，DPR 2），不要缩放。

页面没有 `:hover`、没有 `title` 悬浮提示、没有鼠标依赖；触控目标 ≥44px，选项 78px，数字键盘 44–48px。

---

## 6. systemd（可选，推荐长期运行）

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

注意：`deploy.sh` 安装到**运行它的用户**的 `~/.local`；systemd 服务要用同一个用户运行，或者用 root 执行 `deploy.sh`。不需要虚拟环境路径。

---

## 7. Nginx 反向代理（可选）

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

Socket.IO 路径是 `/battle/socket.io/`，不要额外改写。TLS 由 Nginx 终止（建议课堂也上 HTTPS，但 WebView 需信任证书）。

---

## 8. 备份 / 升级 / 卸载

- **备份**：停服后复制 `data/battle.db`；或 `sqlite3 data/battle.db ".backup backup.db"`。
- **升级**：停服 → 备份 DB → 解压新包覆盖代码（保留 `data/`、`config.json`/环境变量）→ `./deploy.sh`（如依赖有变化）→ `./start.sh`。
- **卸载**：`./stop.sh`；删除项目目录；用户 site-packages 里的依赖可用 `python3 -m pip uninstall ...` 卸载（不影响数据）。

---

## 9. 常见问题

**启动报“依赖未安装”**：先运行 `./deploy.sh`；确认 `python3 -c "import flask, flask_socketio, gevent, gunicorn"` 通过。

**pip 报 externally-managed-environment**：`deploy.sh` 会自动尝试 `--break-system-packages --user`；仍失败会装到 `.packages`，`start.sh` 会自动加 `PYTHONPATH`。

**端口被占用**：换端口 `PORT=8793 ./start.sh`。

**1000 人时 Too many open files**：`start.sh` 已 `ulimit -n 65535`；systemd 用 `LimitNOFILE=65535`。

**页面 404**：检查 `BASE_PATH` 和访问路径；`BASE_PATH=/battle/` 时访问 `/battle/`。

**WebSocket 连不上**：Nginx 需要 `Upgrade/Connection` 头；WebView 需允许明文流量和 WebSocket。

**重启后要重新登录**：未设置固定 `SECRET_KEY`；设置后学生令牌/老师会话可跨重启。

**学生平板打不开**：先在电脑浏览器访问同一地址确认服务器；再检查 WebView 明文流量/DOM storage/Cookie 配置。

---

## 10. 交付包内容

```
hanzi-battle/
├─ deploy.sh / deploy.bat        # 一键部署（无虚拟环境）
├─ start.sh / stop.sh / start.bat # 一键启动/停止
├─ run.py / wsgi.py               # 开发/生产入口
├─ requirements.txt               # Linux 运行依赖
├─ requirements-windows.txt       # Windows 运行依赖（无 gevent/gunicorn）
├─ requirements-test.txt          # 测试依赖
├─ config.env.example / config.json.example
├─ README.md                      # 总说明
├─ app/                           # 源码、模板、前端、本地 Socket.IO
├─ docs/                          # 架构/部署/使用/测试/限制
├─ tests/                         # 压测/浏览器测试/结果
└─ tools/seed_students.py        # 压测学生生成
```
