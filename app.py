#!/usr/bin/env python
# coding: utf-8
"""
医疗器械-电子记录维护平台 - 可视化界面后端
功能：
1. 加载 commits.json（每行一条 JSON）
2. 可视化编辑：时间 / name / email / message
3. 导出修改后的 commits.json
4. 调用 modifier.sh 完成 git 仓库的导出/导入
"""

import json
import os
import re
import shlex
import subprocess
import datetime
import tempfile
import urllib.parse

from flask import Flask, request, jsonify, send_file, render_template, session

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODIFIER_SH = os.path.join(BASE_DIR, "modifier.sh")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024  # 64MB
# session 签名密钥：可通过环境变量 SECRET_KEY 覆盖
app.secret_key = os.environ.get("SECRET_KEY", "nmpa-commit-tool-secret-key-2026")

# 登录账号密码：可通过环境变量覆盖，默认写死
LOGIN_USER = os.environ.get("LOGIN_USER", "master")
LOGIN_PASSWORD = os.environ.get("LOGIN_PASSWORD", "Tuixiang2026")

# 监听地址与端口：可通过环境变量覆盖
# HOST 默认 0.0.0.0，允许通过服务器 IP 访问；本机调试可设 127.0.0.1
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "5001"))


# ================== 登录认证 ==================

@app.before_request
def require_login():
    """除登录接口和静态资源外，所有请求都要求已登录。"""
    path = request.path
    # 放行登录/登出/检查接口
    if path in ("/api/login", "/api/logout", "/api/check_auth"):
        return None
    # 只保护 API 和页面
    if path.startswith("/api/") or path == "/":
        if not session.get("logged_in"):
            if path.startswith("/api/"):
                return jsonify({"ok": False, "error": "未登录", "need_login": True}), 401
            # 页面请求：返回登录页
            return render_template("login.html")
    return None


@app.route("/api/login", methods=["POST"])
def api_login():
    """登录校验。"""
    data = request.get_json(force=True, silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if username == LOGIN_USER and password == LOGIN_PASSWORD:
        session["logged_in"] = True
        session["username"] = username
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "账号或密码错误"}), 401


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/check_auth", methods=["GET"])
def api_check_auth():
    return jsonify({"ok": True, "logged_in": bool(session.get("logged_in")),
                    "username": session.get("username", "")})


# ================== 工具函数 ==================

def parse_commits(text: str):
    """解析 commits.json 文本，返回记录列表。"""
    records = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            # 兼容整个文件是一个 JSON 数组的情况
            pass
    if not records:
        # 尝试整体解析为数组
        try:
            data = json.loads(text)
            if isinstance(data, list):
                records = data
        except json.JSONDecodeError:
            pass
    return records


def get_author(rec):
    """兼容 author 为对象或平铺结构。"""
    if isinstance(rec.get("author"), dict):
        return rec["author"]
    return rec


def set_author(rec, name=None, email=None):
    """设置 name/email，兼容两种结构。"""
    if isinstance(rec.get("author"), dict):
        if name is not None:
            rec["author"]["name"] = name
        if email is not None:
            rec["author"]["email"] = email
    else:
        if name is not None:
            rec["name"] = name
        if email is not None:
            rec["email"] = email
    return rec


def parse_date(s):
    """解析 'YYYY-MM-DD HH:MM:SS+08:00' 格式。"""
    s = s.strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})([+-]\d{2}:\d{2})?$", s)
    if not m:
        return None, None
    dt = datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    tz = m.group(2) or "+08:00"
    return dt, tz


def format_date(dt, tz="+08:00"):
    return dt.strftime("%Y-%m-%d %H:%M:%S") + tz


def parse_txzq_list(text):
    """解析 TXZQ 清单：每行 '编号\t姓名\t时间'。

    返回 [{"id": "TXZQ-12", "dt": datetime}, ...]，时间可能带或不带秒。
    """
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # 优先按 Tab 分割，否则按连续空格分割
        if "\t" in line:
            parts = re.split(r"\t+", line)
        else:
            parts = re.split(r"\s{2,}", line)
        parts = [p.strip() for p in parts if p.strip()]
        if len(parts) < 2:
            continue
        txzq_id = parts[0]
        # 从右往左找第一个能解析为日期的字段（时间列）
        dt = None
        for p in reversed(parts[1:]):
            m = re.match(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(?::(\d{2}))?$", p)
            if not m:
                continue
            date_part = m.group(1) + " " + m.group(2)
            fmt = "%Y-%m-%d %H:%M:%S" if m.group(3) else "%Y-%m-%d %H:%M"
            if m.group(3):
                date_part += ":" + m.group(3)
            try:
                dt = datetime.datetime.strptime(date_part, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            continue
        items.append({"id": txzq_id, "dt": dt})
    return items


def apply_txzq(records, items, template, max_diff_minutes=None, update_date=True):
    """按时间顺序一一对应：最新 commit（第一条）匹配最晚 TXZQ。"""
    if not items:
        return records
    # TXZQ 按时间倒序（最晚在前）
    items_sorted = sorted(items, key=lambda x: x["dt"], reverse=True)
    # commit 按时间倒序（最晚在前），记录原始索引
    order = sorted(
        range(len(records)),
        key=lambda i: (parse_date(records[i].get("date", ""))[0] or datetime.datetime.min),
        reverse=True,
    )
    # 一一对应：第 i 条（最晚）commit 匹配第 i 条（最晚）TXZQ
    for idx, rec_idx in enumerate(order):
        if idx >= len(items_sorted):
            break
        rec = records[rec_idx]
        it = items_sorted[idx]
        msg = template.replace("{编号}", it["id"]).replace("{id}", it["id"])
        rec["message"] = msg
        # 同步时间：把 commit 时间改成 TXZQ 的时间（保留原时区）
        if update_date:
            _, tz = parse_date(rec.get("date", ""))
            rec["date"] = format_date(it["dt"], tz or "+08:00")
    return records


# ================== 页面 ==================

@app.route("/")
def index():
    return render_template("index.html")


# ================== API ==================

@app.route("/api/load", methods=["POST"])
def api_load():
    """上传 commits.json，返回记录列表。"""
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "未收到文件"}), 400
    f = request.files["file"]
    text = f.read().decode("utf-8", errors="replace")
    records = parse_commits(text)
    if not records:
        return jsonify({"ok": False, "error": "未能解析出任何 commit 记录"}), 400
    return jsonify({"ok": True, "records": records, "total": len(records)})


@app.route("/api/load_path", methods=["POST"])
def api_load_path():
    """按文件路径读取 commits.json，返回记录列表。"""
    data = request.get_json(force=True)
    path = data.get("path", "").strip()
    if not path:
        return jsonify({"ok": False, "error": "请填写文件路径"}), 400
    if not os.path.isfile(path):
        return jsonify({"ok": False, "error": f"文件不存在: {path}"}), 400
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": f"读取失败: {e}"}), 400
    records = parse_commits(text)
    if not records:
        return jsonify({"ok": False, "error": "未能解析出任何 commit 记录"}), 400
    return jsonify({"ok": True, "records": records, "total": len(records), "path": path})


@app.route("/api/export_commits", methods=["POST"])
def api_export_commits():
    """通过 SSH 在服务器上导出指定仓库的 commit 历史为 commits.json 格式。"""
    data = request.get_json(force=True)
    ip = (data.get("ip") or "").strip()
    user = (data.get("user") or "root").strip()
    port = (data.get("port") or "22").strip()
    repo_path = (data.get("repo_path") or "").strip()
    if not ip:
        return jsonify({"ok": False, "error": "请填写服务器 IP"}), 400
    if not repo_path:
        return jsonify({"ok": False, "error": "请填写仓库路径"}), 400

    # 在服务器上执行 git log，输出每行一条 JSON
    git_log_cmd = (
        "git -C " + shlex.quote(repo_path) +
        " log --format='%H%x1f%an%x1f%ae%x1f%at%x1f%B%x1e'"
    )
    ssh_base = ["ssh", "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes", "-p", port, f"{user}@{ip}"]
    try:
        proc = subprocess.run(
            ssh_base + [git_log_cmd],
            capture_output=True, text=True, timeout=300
        )
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "导出超时（5 分钟）"}), 500
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)}), 500

    if proc.returncode != 0:
        return jsonify({"ok": False, "error": proc.stderr or proc.stdout or "导出失败"}), 500

    # 解析 git log 输出
    records = []
    for entry in proc.stdout.split("\x1e"):
        entry = entry.strip()
        if not entry:
            continue
        parts = entry.split("\x1f")
        if len(parts) < 5:
            continue
        commit_id, name, email, ts_str, message = parts[0], parts[1], parts[2], parts[3], parts[4]
        try:
            ts = int(ts_str)
            dt = datetime.datetime.fromtimestamp(
                ts, tz=datetime.timezone(datetime.timedelta(hours=8))
            )
            date_str = dt.strftime("%Y-%m-%d %H:%M:%S+08:00")
        except ValueError:
            date_str = ts_str
        records.append({
            "id": commit_id,
            "author": {"email": email, "name": name},
            "date": date_str,
            "message": message.strip()
        })

    if not records:
        return jsonify({"ok": False, "error": "仓库没有 commit 记录"}), 400

    return jsonify({"ok": True, "records": records, "total": len(records),
                    "repo_path": repo_path})


@app.route("/api/parse_excel", methods=["POST"])
def api_parse_excel():
    """解析 Excel，返回表头、行数据，供前端选择模块列/仓库列后分组。"""
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "未收到文件"}), 400
    f = request.files["file"]
    try:
        import openpyxl
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": f"Excel 解析失败: {e}"}), 400

    sheets = []
    for ws in wb.worksheets:
        rows = []
        for row in ws.iter_rows(values_only=True):
            # 跳过完全空行
            if all(c is None or str(c).strip() == "" for c in row):
                continue
            rows.append(["" if c is None else str(c).strip() for c in row])
        # 处理合并单元格：对每列做向下填充（forward fill）
        if rows:
            ncols = max(len(r) for r in rows)
            for r in rows:
                while len(r) < ncols:
                    r.append("")
            for col in range(ncols):
                last = ""
                for r in rows:
                    if r[col] == "":
                        r[col] = last
                    else:
                        last = r[col]
        sheets.append({"name": ws.title, "rows": rows})
    wb.close()
    return jsonify({"ok": True, "sheets": sheets})


@app.route("/api/clone", methods=["POST"])
def api_clone():
    """批量 clone 仓库到本地服务器（通过 SSH 执行）。"""
    data = request.get_json(force=True)
    repos = data.get("repos", [])
    server = data.get("server", {})
    if not repos:
        return jsonify({"ok": False, "error": "没有要 clone 的仓库"}), 400

    ip = (server.get("ip") or "").strip()
    user = (server.get("user") or "root").strip()
    port = (server.get("port") or "22").strip()
    local_dir = (server.get("local_dir") or "").strip()
    src_ssh_port = (server.get("src_ssh_port") or "").strip()
    src_ssh_key = (server.get("src_ssh_key") or "").strip()
    if not ip:
        return jsonify({"ok": False, "error": "请填写本地服务器 IP"}), 400
    if not local_dir:
        return jsonify({"ok": False, "error": "请填写本地目录"}), 400

    ssh_base = ["ssh", "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes", "-p", port, f"{user}@{ip}"]

    # 源仓库 SSH 配置：设置 GIT_SSH_COMMAND 让 git 用指定端口/密钥访问源仓库
    git_ssh_prefix = ""
    if src_ssh_port or src_ssh_key:
        ssh_opts = ["-o", "StrictHostKeyChecking=no"]
        if src_ssh_port:
            ssh_opts += ["-p", src_ssh_port]
        if src_ssh_key:
            ssh_opts += ["-i", src_ssh_key]
        git_ssh_prefix = "GIT_SSH_COMMAND=" + shlex.quote("ssh " + " ".join(ssh_opts)) + " "

    results = []
    for repo in repos:
        url = (repo.get("url") or "").strip()
        name = (repo.get("name") or "").strip()
        module = (repo.get("module") or "").strip()
        branch = (repo.get("branch") or "").strip()
        commit = (repo.get("commit") or "").strip()
        shallow = bool(repo.get("shallow", False))
        # 过滤无效 commitId：空、/、- 等直接忽略，按分支 clone
        if commit in ("", "/", "-", "None", "null"):
            commit = ""
        if not url:
            results.append({"url": url, "ok": False, "error": "地址为空"})
            continue
        # 目标目录名：用户指定，否则从 URL 推断
        if not name:
            name = url.rstrip("/").split("/")[-1]
            if name.endswith(".git"):
                name = name[:-4]
        # 有模块名时，clone 到 <本地目录>/<模块>/<目录名>
        if module:
            dest = f"{local_dir.rstrip('/')}/{module}/{name}"
        else:
            dest = f"{local_dir.rstrip('/')}/{name}"

        # 构造远程 shell 命令
        clone_cmd = ["git", "clone"]
        if branch:
            clone_cmd += ["-b", branch]
        if shallow:
            # 浅克隆：只拉取前 100 条记录
            clone_cmd += ["--single-branch", "--depth=100"]
        clone_cmd += [url, dest]
        shell = "mkdir -p " + shlex.quote(os.path.dirname(dest)) + " && " + \
                git_ssh_prefix + " ".join(shlex.quote(c) for c in clone_cmd)

        warning = ""
        if commit and not shallow:
            # commitId 可能不在 clone 的分支上，先 fetch 所有分支再 checkout
            # checkout 失败不致命：回退到分支最新，并给出警告
            shell += " && " + git_ssh_prefix + "git -C " + shlex.quote(dest) + \
                     " fetch --all --tags"
            shell += " && (git -C " + shlex.quote(dest) + " checkout " + shlex.quote(commit) + \
                     " || echo 'WARN: commitId " + commit + " 不存在，已回退到分支最新')"

        try:
            proc = subprocess.run(
                ssh_base + [shell],
                capture_output=True, text=True, timeout=600
            )
            if proc.returncode == 0:
                if "WARN:" in (proc.stdout or ""):
                    warning = "commitId 不存在，已回退到分支最新"
                results.append({"url": url, "dir": dest, "ok": True,
                                "output": proc.stdout, "warning": warning})
            else:
                results.append({"url": url, "dir": dest, "ok": False,
                                "error": (proc.stderr or proc.stdout or "clone 失败")})
        except subprocess.TimeoutExpired:
            results.append({"url": url, "ok": False, "error": "clone 超时（10 分钟）"})
        except Exception as e:  # noqa: BLE001
            results.append({"url": url, "ok": False, "error": str(e)})

    ok_count = sum(1 for r in results if r.get("ok"))
    return jsonify({"ok": True, "results": results,
                    "ok_count": ok_count, "total": len(results),
                    "target": f"{user}@{ip}:{local_dir}"})


@app.route("/api/git_commit", methods=["POST"])
def api_git_commit():
    """在服务器上对指定仓库执行 git add . && git commit。"""
    data = request.get_json(force=True)
    ip = (data.get("ip") or "").strip()
    user = (data.get("user") or "root").strip()
    port = (data.get("port") or "22").strip()
    repo_path = (data.get("repo_path") or "").strip()
    message = (data.get("message") or "add files").strip()
    if not ip:
        return jsonify({"ok": False, "error": "请填写服务器 IP"}), 400
    if not repo_path:
        return jsonify({"ok": False, "error": "请填写仓库路径"}), 400

    ssh_base = ["ssh", "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes", "-p", port, f"{user}@{ip}"]
    shell = "git -C " + shlex.quote(repo_path) + " add . && " + \
            "git -C " + shlex.quote(repo_path) + " commit -m " + shlex.quote(message)
    try:
        proc = subprocess.run(ssh_base + [shell], capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "提交超时（5 分钟）"}), 500
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)}), 500

    if proc.returncode != 0:
        return jsonify({"ok": False, "error": proc.stderr or proc.stdout or "提交失败"}), 500
    return jsonify({"ok": True, "output": proc.stdout or proc.stderr or "提交成功",
                    "repo_path": repo_path})


@app.route("/api/list_dirs", methods=["POST"])
def api_list_dirs():
    """列出服务器上指定目录下的子目录（用于归档操作）。"""
    data = request.get_json(force=True)
    ip = (data.get("ip") or "").strip()
    user = (data.get("user") or "root").strip()
    port = (data.get("port") or "22").strip()
    base_dir = (data.get("base_dir") or "").strip()
    if not ip:
        return jsonify({"ok": False, "error": "请填写服务器 IP"}), 400
    if not base_dir:
        return jsonify({"ok": False, "error": "请填写目录路径"}), 400

    ssh_base = ["ssh", "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes", "-p", port, f"{user}@{ip}"]
    # 列出子目录（只列目录，不列文件）；通配符不能 quote，否则不展开
    shell = "ls -d " + shlex.quote(base_dir.rstrip("/")) + "/*/ 2>/dev/null"
    try:
        proc = subprocess.run(ssh_base + [shell], capture_output=True, text=True, timeout=60)
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)}), 500

    if proc.returncode != 0:
        return jsonify({"ok": False, "error": proc.stderr or "目录不存在或无法访问"}), 500

    dirs = []
    for line in proc.stdout.splitlines():
        line = line.strip().rstrip("/")
        if line:
            dirs.append({"path": line, "name": os.path.basename(line)})
    return jsonify({"ok": True, "dirs": dirs, "base_dir": base_dir})


@app.route("/api/move_dirs", methods=["POST"])
def api_move_dirs():
    """在服务器上移动目录（归档）：把多个目录移动到目标目录下。"""
    data = request.get_json(force=True)
    ip = (data.get("ip") or "").strip()
    user = (data.get("user") or "root").strip()
    port = (data.get("port") or "22").strip()
    target = (data.get("target") or "").strip()   # 目标目录（A）
    sources = data.get("sources", [])              # 要移动的目录列表（B、C）
    remove_git = data.get("remove_git", True)      # 是否删除源目录下的 .git*
    if not ip:
        return jsonify({"ok": False, "error": "请填写服务器 IP"}), 400
    if not target:
        return jsonify({"ok": False, "error": "请填写目标目录"}), 400
    if not sources:
        return jsonify({"ok": False, "error": "请选择要移动的目录"}), 400

    ssh_base = ["ssh", "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes", "-p", port, f"{user}@{ip}"]

    results = []
    for src in sources:
        src = src.strip()
        if not src:
            continue
        # 目标路径：target/源目录名
        name = os.path.basename(src.rstrip("/"))
        dest = target.rstrip("/") + "/" + name
        # 防止把目录移到自己里面
        if src.rstrip("/") == target.rstrip("/"):
            results.append({"src": src, "ok": False, "error": "不能把目录移动到自身"})
            continue
        if dest.rstrip("/") == src.rstrip("/"):
            results.append({"src": src, "ok": False, "error": "目标位置与源位置相同"})
            continue
        # 移动前先删除源目录下的 .git*（.git 目录、.gitignore 等），可选
        # 注意：通配符 * 不能 quote，否则 shell 不展开
        if remove_git:
            shell = "rm -rf " + shlex.quote(src.rstrip("/")) + "/.git* && " + \
                    "mkdir -p " + shlex.quote(target) + " && mv " + \
                    shlex.quote(src) + " " + shlex.quote(dest)
        else:
            shell = "mkdir -p " + shlex.quote(target) + " && mv " + \
                    shlex.quote(src) + " " + shlex.quote(dest)
        try:
            proc = subprocess.run(ssh_base + [shell], capture_output=True, text=True, timeout=120)
            if proc.returncode == 0:
                results.append({"src": src, "dest": dest, "ok": True})
            else:
                results.append({"src": src, "ok": False,
                                "error": proc.stderr or proc.stdout or "移动失败"})
        except Exception as e:  # noqa: BLE001
            results.append({"src": src, "ok": False, "error": str(e)})

    ok_count = sum(1 for r in results if r.get("ok"))
    return jsonify({"ok": True, "results": results,
                    "ok_count": ok_count, "total": len(results)})


@app.route("/api/apply", methods=["POST"])
def api_apply():
    """应用批量规则，返回修改后的记录。"""
    data = request.get_json(force=True)
    records = data.get("records", [])
    rules = data.get("rules", {})

    # ---- 时间规则 ----
    time_rule = rules.get("time", {})
    if time_rule.get("enabled"):
        start = time_rule.get("start")
        end = time_rule.get("end")
        tz = time_rule.get("tz", "+08:00")
        t_start, _ = parse_date(start + tz if start and not re.search(r"[+-]\d{2}:\d{2}$", start) else start)
        t_end, _ = parse_date(end + tz if end and not re.search(r"[+-]\d{2}:\d{2}$", end) else end)
        if t_start and t_end:
            total = len(records)
            duration = (t_end - t_start).total_seconds()
            for i, rec in enumerate(records):
                ratio = i / (total - 1) if total > 1 else 0
                new_dt = t_start + datetime.timedelta(seconds=int(ratio * duration))
                rec["date"] = format_date(new_dt, tz)

    # ---- 作者规则 ----
    author_rule = rules.get("author", {})
    if author_rule.get("enabled"):
        name = author_rule.get("name")
        email = author_rule.get("email")
        for rec in records:
            set_author(rec, name=name if name else None, email=email if email else None)

    # ---- message 规则 ----
    msg_rule = rules.get("message", {})
    if msg_rule.get("enabled"):
        for rec in records:
            msg = rec.get("message", "")
            # 1) 正则替换（可多条）
            for rep in msg_rule.get("replacements", []):
                pattern = rep.get("pattern")
                repl = rep.get("replacement", "")
                use_regex = rep.get("regex", False)
                if not pattern:
                    continue
                try:
                    if use_regex:
                        msg = re.sub(pattern, repl, msg)
                    else:
                        msg = msg.replace(pattern, repl)
                except re.error:
                    pass
            # 2) 删除匹配行
            for pattern in msg_rule.get("remove_lines", []):
                if not pattern:
                    continue
                try:
                    lines = [ln for ln in msg.splitlines() if not re.search(pattern, ln)]
                    msg = "\n".join(lines)
                except re.error:
                    pass
            # 3) 前缀 / 后缀
            prefix = msg_rule.get("prefix", "")
            suffix = msg_rule.get("suffix", "")
            if prefix:
                msg = prefix + msg
            if suffix:
                msg = msg + suffix
            # 4) 映射表（精确匹配）
            mapping = msg_rule.get("mapping", {})
            if msg in mapping:
                msg = mapping[msg]
            rec["message"] = msg

    # ---- TXZQ 规则（根据时间自动生成 message）----
    txzq_rule = rules.get("txzq", {})
    if txzq_rule.get("enabled"):
        items = parse_txzq_list(txzq_rule.get("list", ""))
        template = txzq_rule.get("template", "修复了{编号} Bug") or "修复了{编号} Bug"
        max_diff = txzq_rule.get("max_diff_minutes")
        if items:
            apply_txzq(records, items, template, max_diff)

    return jsonify({"ok": True, "records": records, "total": len(records)})


@app.route("/api/export", methods=["POST"])
def api_export():
    """导出修改后的 commits.json。"""
    data = request.get_json(force=True)
    records = data.get("records", [])
    tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    for rec in records:
        tmp.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tmp.close()
    return send_file(tmp.name, as_attachment=True, download_name="commits_result.json",
                     mimetype="application/json")


@app.route("/api/save", methods=["POST"])
def api_save():
    """将修改后的内容保存到项目目录（供 modifier.sh 导入使用）。"""
    data = request.get_json(force=True)
    filename = data.get("filename", "commits_result.json")
    content = data.get("content", "")
    # 防止路径穿越
    filename = os.path.basename(filename)
    if not filename.endswith(".json"):
        filename += ".json"
    path = os.path.join(BASE_DIR, filename)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return jsonify({"ok": True, "path": path})


@app.route("/api/upload_result", methods=["POST"])
def api_upload_result():
    """把 commits_result.json 上传到服务器指定目录（供导入使用）。"""
    data = request.get_json(force=True)
    ip = (data.get("ip") or "").strip()
    user = (data.get("user") or "root").strip()
    port = (data.get("port") or "22").strip()
    target_dir = (data.get("target_dir") or "").strip()
    content = data.get("content", "")
    if not ip:
        return jsonify({"ok": False, "error": "请填写服务器 IP"}), 400
    if not target_dir:
        return jsonify({"ok": False, "error": "请填写目标目录"}), 400
    if not content:
        return jsonify({"ok": False, "error": "内容为空"}), 400

    # 先写到本地临时文件，再 scp 到服务器
    tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    tmp.write(content)
    tmp.close()
    remote_path = target_dir.rstrip("/") + "/commits_result.json"
    try:
        proc = subprocess.run(
            ["scp", "-o", "StrictHostKeyChecking=no", "-o", "BatchMode=yes",
             "-P", port, tmp.name, f"{user}@{ip}:{remote_path}"],
            capture_output=True, text=True, timeout=120
        )
    except subprocess.TimeoutExpired:
        os.unlink(tmp.name)
        return jsonify({"ok": False, "error": "上传超时（2 分钟）"}), 500
    except Exception as e:  # noqa: BLE001
        os.unlink(tmp.name)
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass

    if proc.returncode != 0:
        return jsonify({"ok": False, "error": proc.stderr or proc.stdout or "上传失败"}), 500
    return jsonify({"ok": True, "remote_path": remote_path})


# 导入任务状态（内存中保存）
import threading
import time

IMPORT_TASKS = {}  # task_id -> {status, log_file, ...}


@app.route("/api/import_commits", methods=["POST"])
def api_import_commits():
    """在服务器上执行 docker 导入命令（后台执行，输出写到服务器日志文件）。"""
    data = request.get_json(force=True)
    ip = (data.get("ip") or "").strip()
    user = (data.get("user") or "root").strip()
    port = (data.get("port") or "22").strip()
    repo_path = (data.get("repo_path") or "").strip()
    json_file = (data.get("json_file") or "commits_result.json").strip()
    if not ip:
        return jsonify({"ok": False, "error": "请填写服务器 IP"}), 400
    if not repo_path:
        return jsonify({"ok": False, "error": "请填写仓库路径"}), 400

    # 使用自研脚本 apply_commits.py（支持 message 修改），
    # 先上传脚本到服务器，再执行
    json_dir = os.path.dirname(json_file) or "."
    log_file = json_dir.rstrip("/") + "/import_log.txt"
    script_local = os.path.join(BASE_DIR, "apply_commits.py")
    script_remote = json_dir.rstrip("/") + "/apply_commits.py"

    ssh_base = ["ssh", "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes", "-p", port, f"{user}@{ip}"]

    task_id = str(int(time.time() * 1000))
    IMPORT_TASKS[task_id] = {
        "status": "running",
        "ip": ip, "user": user, "port": port,
        "log_file": log_file,
    }

    def run_import():
        try:
            # 1. 上传脚本到服务器
            scp_proc = subprocess.run(
                ["scp", "-o", "StrictHostKeyChecking=no", "-o", "BatchMode=yes",
                 "-P", port, script_local, f"{user}@{ip}:{script_remote}"],
                capture_output=True, text=True, timeout=60
            )
            if scp_proc.returncode != 0:
                IMPORT_TASKS[task_id]["status"] = "failed"
                IMPORT_TASKS[task_id]["error"] = "上传脚本失败: " + (scp_proc.stderr or scp_proc.stdout)
                return
            # 2. 在服务器上执行脚本
            shell = (
                "python3 " + shlex.quote(script_remote) + " " +
                shlex.quote(repo_path) + " " + shlex.quote(json_file) +
                " > " + shlex.quote(log_file) + " 2>&1"
            )
            proc = subprocess.run(ssh_base + [shell], capture_output=True, text=True, timeout=1800)
            # 读取日志判断是否真的失败
            log_shell = "tail -c 200000 " + shlex.quote(log_file) + " 2>/dev/null"
            log_proc = subprocess.run(ssh_base + [log_shell], capture_output=True, text=True, timeout=30)
            log = log_proc.stdout or ""
            failed_markers = ["Traceback", "fatal:", "could not write", "can't remove",
                              "CalledProcessError", "FileNotFoundError", "ERROR:"]
            has_error = any(m in log for m in failed_markers)
            if proc.returncode == 0 and not has_error:
                IMPORT_TASKS[task_id]["status"] = "done"
            elif has_error:
                IMPORT_TASKS[task_id]["status"] = "failed"
                IMPORT_TASKS[task_id]["error"] = log[-2000:]
            else:
                IMPORT_TASKS[task_id]["status"] = "done"
            IMPORT_TASKS[task_id]["returncode"] = proc.returncode
        except subprocess.TimeoutExpired:
            IMPORT_TASKS[task_id]["status"] = "failed"
            IMPORT_TASKS[task_id]["error"] = "导入超时（30 分钟）"
        except Exception as e:  # noqa: BLE001
            IMPORT_TASKS[task_id]["status"] = "failed"
            IMPORT_TASKS[task_id]["error"] = str(e)

    t = threading.Thread(target=run_import, daemon=True)
    t.start()
    return jsonify({"ok": True, "task_id": task_id, "log_file": log_file})


@app.route("/api/import_log", methods=["POST"])
def api_import_log():
    """读取服务器上的导入日志文件内容。"""
    data = request.get_json(force=True)
    task_id = (data.get("task_id") or "").strip()
    task = IMPORT_TASKS.get(task_id)
    if not task:
        return jsonify({"ok": False, "error": "任务不存在"}), 400

    ssh_base = ["ssh", "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes", "-p", task["port"],
                f"{task['user']}@{task['ip']}"]
    shell = "tail -c 200000 " + shlex.quote(task["log_file"]) + " 2>/dev/null"
    try:
        proc = subprocess.run(ssh_base + [shell], capture_output=True, text=True, timeout=30)
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)}), 500

    log = proc.stdout or ""
    status = task.get("status", "running")
    # 如果任务已完成但日志文件已不存在（容器退出后清理），返回完成状态
    if status == "done" and not log:
        log = "导入已完成（日志文件已清理）"
    return jsonify({"ok": True, "status": status,
                    "log": log, "error": task.get("error", "")})


def _embed_http_cred(url, user, password):
    """把用户名密码嵌入 http(s) URL（用于 HTTP 推送认证）。"""
    if not user or not url.lower().startswith(("http://", "https://")):
        return url
    m = re.match(r"^(https?://)(.+)$", url, re.IGNORECASE)
    if not m:
        return url
    scheme = m.group(1)
    rest = m.group(2)
    # 去掉可能已存在的 userinfo
    if "@" in rest:
        rest = rest.split("@", 1)[1]
    cred = urllib.parse.quote(user, safe="") + ":" + urllib.parse.quote(password or "", safe="")
    return scheme + cred + "@" + rest


@app.route("/api/git_push", methods=["POST"])
def api_git_push():
    """在服务器上执行 git remote / push 操作。"""
    data = request.get_json(force=True)
    ip = (data.get("ip") or "").strip()
    user = (data.get("user") or "root").strip()
    port = (data.get("port") or "22").strip()
    repo_path = (data.get("repo_path") or "").strip()
    action = (data.get("action") or "").strip()   # rename / add / remove / ls / push
    remote_url = (data.get("remote_url") or "").strip()
    branch = (data.get("branch") or "dev").strip()
    http_user = (data.get("http_user") or "").strip()
    http_pass = data.get("http_pass") or ""
    if not ip:
        return jsonify({"ok": False, "error": "请填写服务器 IP"}), 400
    if not repo_path:
        return jsonify({"ok": False, "error": "请填写仓库路径"}), 400

    git = "git -C " + shlex.quote(repo_path)
    if action == "remove":
        shell = git + " remote remove origin"
    elif action == "branches":
        shell = git + " branch -a"
    elif action == "add":
        if not remote_url:
            return jsonify({"ok": False, "error": "请填写新远程仓库地址"}), 400
        # HTTP 地址 + 用户名密码：把凭据嵌入 URL
        add_url = _embed_http_cred(remote_url, http_user, http_pass)
        shell = git + " remote add origin " + shlex.quote(add_url)
    elif action == "ls":
        # HTTP 地址 + 用户名密码：用带凭据的 URL 验证
        if http_user and remote_url.lower().startswith(("http://", "https://")):
            ls_url = _embed_http_cred(remote_url, http_user, http_pass)
            shell = git + " ls-remote " + shlex.quote(ls_url)
        else:
            shell = git + " ls-remote origin"
    elif action == "push":
        if not branch:
            return jsonify({"ok": False, "error": "请填写分支名"}), 400
        # HTTP 地址 + 用户名密码：直接用带凭据的 URL 推送（不依赖 origin）
        if http_user and remote_url.lower().startswith(("http://", "https://")):
            push_url = _embed_http_cred(remote_url, http_user, http_pass)
            shell = git + " push -u " + shlex.quote(push_url) + " " + shlex.quote(branch) + " --force"
        else:
            # 先 fetch 更新远程跟踪引用（容错：空仓库/无远程时忽略），
            # 否则 --force-with-lease 会因缺少 origin/<branch> 跟踪引用而失败
            shell = (
                git + " fetch origin " + shlex.quote(branch) + " 2>/dev/null; " +
                git + " push -u origin " + shlex.quote(branch) + " --force-with-lease"
            )
    else:
        return jsonify({"ok": False, "error": "action 必须是 add/remove/branches/ls/push"}), 400

    ssh_base = ["ssh", "-o", "StrictHostKeyChecking=no",
                "-o", "BatchMode=yes", "-p", port, f"{user}@{ip}"]
    try:
        proc = subprocess.run(ssh_base + [shell], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "操作超时（10 分钟）"}), 500
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)}), 500

    output = (proc.stdout or "") + (proc.stderr or "")

    # SSH 方式下 --force-with-lease 仍失败时（如远程为空仓库、跟踪引用过期），回退到 --force
    if action == "push" and proc.returncode != 0 and not (http_user and remote_url.lower().startswith(("http://", "https://"))):
        shell_force = git + " push -u origin " + shlex.quote(branch) + " --force"
        try:
            proc2 = subprocess.run(ssh_base + [shell_force], capture_output=True, text=True, timeout=600)
        except Exception as e:  # noqa: BLE001
            return jsonify({"ok": False, "output": output + "\n回退 --force 失败: " + str(e)}), 500
        output += "\n\n[--force-with-lease 失败，已回退 --force]\n" + (proc2.stdout or "") + (proc2.stderr or "")
        return jsonify({"ok": proc2.returncode == 0, "output": output,
                        "returncode": proc2.returncode})

    return jsonify({"ok": proc.returncode == 0, "output": output,
                    "returncode": proc.returncode})


if __name__ == "__main__":
    app.run(host=HOST, port=PORT, debug=False)
