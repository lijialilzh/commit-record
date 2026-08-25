#!/usr/bin/env python3
# 在服务器上运行：导出当前 git 仓库的 commit 历史为 commits.json 格式（每行一条 JSON）
# 用法：cd /path/to/repo && python3 export_commits.py
import json
import subprocess
import sys
import datetime

def main():
    # 用不可见分隔符 \x1f(unit) 和 \x1e(record) 避免 message 中的换行/特殊字符干扰
    proc = subprocess.run(
        ["git", "log", "--format=%H%x1f%an%x1f%ae%x1f%at%x1f%B%x1e"],
        capture_output=True, text=True
    )
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        sys.exit(1)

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

    for r in records:
        print(json.dumps(r, ensure_ascii=False))

if __name__ == "__main__":
    main()
