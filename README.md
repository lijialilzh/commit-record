# 医疗器械-电子记录维护平台

针对 NMPA 合规场景的 Git commit 历史修改工具，提供**可视化界面**，支持自定义修改 commit 的**时间、作者（name/email）、提交信息（message）**，并支持登录认证。

## 功能

- 🔐 登录认证（默认账号 `master` / 密码 `Tuixiang2026`，可通过环境变量修改）
- 📄 加载 `commits.json`（每行一条 JSON，或整个 JSON 数组）
- ⏱ 时间分配：第 1 条（最新）→ 开始时间，最后 1 条（最早）→ 结束时间，中间均匀分布
- 🗓 根据时间自动生成 Message（TXZQ 清单，按时间顺序一一对应）
- 👤 作者统一替换：name / email
- 💬 Message 修改：查找替换（正则）、删除行、前缀/后缀
- ✏️ 逐条手动编辑（表格内直接改）
- ⬇ 导出 `commits_result.json`
- 📤/⚠ 调用 `modifier.sh` 从 Git 仓库导出 / 导入（Docker）
- 🚀 Push 到新仓库（支持 SSH / HTTP + 用户名密码）

## 目录结构

```
commit-record/
├── app.py              # Flask 后端
├── templates/
│   ├── index.html      # 可视化界面
│   └── login.html      # 登录页
├── modifier.sh         # Git 仓库导出/导入脚本（Docker）
├── apply_commits.py    # 服务器端重写历史脚本
├── export_commits.py   # 服务器端导出脚本
├── start.sh            # 启动脚本
├── requirements.txt
└── README.md
```

## 快速开始

### 1. 安装依赖

```bash
cd commit-record
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### 2. 启动服务

```bash
# 方式一：直接启动（默认监听 0.0.0.0:5001，可通过服务器 IP 访问）
.venv/bin/python app.py

# 方式二：用启动脚本
chmod +x start.sh
./start.sh
```

浏览器打开 `http://<服务器IP>:5001`，输入账号密码登录。

## 部署到任意服务器

服务支持通过**环境变量**配置，无需改代码即可部署到任意服务器。支持两种方式：**Docker 部署**（推荐）和**直接运行**。

### 方式一：Docker 部署（推荐）

#### 1. 构建镜像

```bash
cd commit-record
docker build -t commit-record:latest .
```

#### 2. 运行容器

```bash
# 默认端口 5001
docker run -d --name commit-record -p 5001:5001 commit-record:latest

# 指定端口和密码
docker run -d --name commit-record \
  -p 8080:5001 \
  -e LOGIN_USER=master \
  -e LOGIN_PASSWORD=MyPass123 \
  commit-record:latest
```

#### 3. 使用 docker-compose（推荐）

```bash
# 默认配置启动
docker compose up -d

# 指定端口和密码
PORT=8080 LOGIN_PASSWORD=MyPass123 docker compose up -d
```

启动后浏览器访问 `http://<服务器IP>:5001`（或你映射的端口）。

### 方式二：直接运行

```bash
# 安装依赖
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# 启动（默认 0.0.0.0:5001）
.venv/bin/python app.py
```

### 环境变量说明

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `HOST` | `0.0.0.0` | 监听地址。`0.0.0.0` 允许外部通过服务器 IP 访问；本机调试可设 `127.0.0.1` |
| `PORT` | `5001` | 监听端口 |
| `LOGIN_USER` | `master` | 登录账号 |
| `LOGIN_PASSWORD` | `Tuixiang2026` | 登录密码 |
| `SECRET_KEY` | 内置值 | session 签名密钥，生产环境建议自定义 |

### 后台常驻运行（直接运行方式）

```bash
# 使用 nohup 后台运行
nohup .venv/bin/python app.py > app.log 2>&1 &
```

### systemd 服务配置（可选，直接运行方式）

创建 `/etc/systemd/system/commit-record.service`：

```ini
[Unit]
Description=Medical Device Electronic Record Platform
After=network.target

[Service]
WorkingDirectory=/path/to/commit-record
ExecStart=/path/to/commit-record/.venv/bin/python app.py
Environment=HOST=0.0.0.0
Environment=PORT=5001
Environment=LOGIN_USER=master
Environment=LOGIN_PASSWORD=Tuixiang2026
Restart=always

[Install]
WantedBy=multi-user.target
```

然后：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now commit-record
```

## 使用流程

1. **登录**：输入账号密码
2. **Clone**：批量 clone 仓库到本地服务器
3. **导出**：从服务器导出 commits.json
4. **编辑**：配置规则、逐条编辑
5. **导出结果**：上传 commits_result.json 到服务器
6. **导入**：重写仓库历史，并 Push 到新仓库

## 数据格式

`commits.json` 每行一条：

```json
{"id": "6a5c2d...", "author": {"email": "lpeng@infervision.com", "name": "lpeng"}, "date": "2026-04-28 11:01:46+08:00", "message": "fix: 修改接口传参"}
```

## 注意事项

- 导入会**重写 Git 历史**，操作前务必备份仓库
- 时间分配按记录顺序：第 1 条 = 开始时间，最后 1 条 = 结束时间
- 生产环境建议通过环境变量修改默认密码和 `SECRET_KEY`
- 界面预置了常见清洗规则（删除 `See merge request`、`Merge branch`、`fix TH-xxxx` 等），可按需增删
