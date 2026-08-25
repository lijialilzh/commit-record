#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
在服务器上执行：读取 commits_result.json，用 git filter-branch 重写
author/date/message。不依赖 docker 镜像的 --modify（它不支持 message）。
"""
import json
import os
import subprocess
import sys

REPO_PATH = sys.argv[1] if len(sys.argv) > 1 else "/var/lib/repo"
JSON_FILE = sys.argv[2] if len(sys.argv) > 2 else "commits_result.json"
CHUNK_SIZE = 20

# 1. 读取 commits_result.json
records = []
with open(JSON_FILE, "r", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line:
            records.append(json.loads(line))

# 2. 生成 message 映射文件（JSON 格式，避免换行/特殊字符问题）
msg_map = {}
for r in records:
    msg_map[r["id"]] = r.get("message", "")
msg_map_path = "/tmp/msg_map.json"
with open(msg_map_path, "w", encoding="utf-8") as f:
    json.dump(msg_map, f, ensure_ascii=False)

# 3. 写 msg-filter 脚本
msg_filter_path = "/tmp/msg_filter.py"
with open(msg_filter_path, "w", encoding="utf-8") as f:
    f.write('''#!/usr/bin/env python3
import os, json, sys
commit = os.environ.get("GIT_COMMIT", "")
try:
    msg_map = json.load(open("/tmp/msg_map.json", encoding="utf-8"))
except Exception:
    msg_map = {}
if commit in msg_map:
    sys.stdout.write(msg_map[commit])
else:
    sys.stdout.write(sys.stdin.read())
''')

# 4. 生成 env-filter 模板（改 author/date）
def env_filter(obj):
    return '''
        if test "$GIT_COMMIT" = "{commit_id}"
        then
            GIT_AUTHOR_NAME="{user}"
            GIT_AUTHOR_EMAIL="{email}"
            GIT_AUTHOR_DATE="{date}"
            GIT_COMMITTER_NAME="{user}"
            GIT_COMMITTER_EMAIL="{email}"
            GIT_COMMITTER_DATE="{date}"
        fi
        '''.format(
        commit_id=obj.get("id"),
        date=obj.get("date"),
        user=obj.get("author", {}).get("name", ""),
        email=obj.get("author", {}).get("email", ""),
    )

# 5. 分块执行 filter-branch（env-filter 分块，msg-filter 固定）
def chunks(lst, n):
    for i in range(0, len(lst), n):
        yield lst[i:i + n]

for i, chunk in enumerate(chunks(records, CHUNK_SIZE)):
    env = "".join(env_filter(r) for r in chunk)
    cmd = (
        f"git -C {REPO_PATH} filter-branch -f "
        f"--env-filter '{env}' "
        f"--msg-filter 'python3 {msg_filter_path}' -- --all"
    )
    print(f"[{i+1}/{ (len(records)+CHUNK_SIZE-1)//CHUNK_SIZE }] 处理 {len(chunk)} 条...", flush=True)
    proc = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if proc.returncode != 0:
        # filter-branch 的 WARNING 不影响，只有真正的错误才退出
        err = (proc.stderr or "") + (proc.stdout or "")
        if "Traceback" in err or "fatal:" in err or "could not write" in err:
            print("ERROR: " + err, file=sys.stderr, flush=True)
            sys.exit(1)
    # 输出进度（Rewrite 行）
    out = (proc.stdout or "") + (proc.stderr or "")
    for line in out.splitlines():
        if "Rewrite" in line or "WARNING" in line:
            print(line, flush=True)

print("DONE", flush=True)
