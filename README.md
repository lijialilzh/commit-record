# NMPA Commit 修改工具

针对 NMPA 合规场景的 Git commit 历史修改工具，提供**可视化界面**，支持自定义修改 commit 的**时间、作者（name/email）、提交信息（message）**。

## 功能

- 📄 加载 `commits.json`（每行一条 JSON，或整个 JSON 数组）
- ⏱ 时间分配：第 1 条（最新）→ 开始时间，最后 1 条（最早）→ 结束时间，中间均匀分布
- 👤 作者统一替换：name / email
- 💬 Message 修改：
  - 查找替换（支持正则）
  - 删除包含指定内容的行（正则）
  - 前缀 / 后缀
- ✏️ 逐条手动编辑（表格内直接改）
- ⬇ 导出 `commits_result.json`
- 📤/⚠ 调用 `modifier.sh` 从 Git 仓库导出 / 导入（Docker）

## 目录结构

```
commit/
├── app.py              # Flask 后端
├── templates/
│   └── index.html      # 可视化界面
├── modifier.sh         # Git 仓库导出/导入脚本（Docker）
├── requirements.txt
└── README.md
```

## 快速开始

### 1. 安装依赖

```bash
cd commit
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### 2. 启动服务

```bash
.venv/bin/python app.py
```

浏览器打开 http://127.0.0.1:5000

### 3. 使用流程

1. **加载**：拖入或选择 `commits.json`
2. **规则**：配置时间区间、作者、message 规则，点「应用规则」
3. **编辑**：在表格中逐条微调
4. **导出**：下载 `commits_result.json`，或「保存到项目目录」
5. **Git 操作**（可选）：
   - 填仓库路径，点「从仓库导出 commits.json」→ 重新加载
   - 修改完成后点「导入修改到仓库」（会重写历史，**务必先备份**）

## 从 Git 仓库导出 / 导入

`modifier.sh` 依赖 Docker 镜像 `hub.infervision.com/dev/git-filter-branch:0.1`：

```bash
# 导出
bash modifier.sh export /path/to/repo

# 导入（json 文件需在当前目录）
bash modifier.sh modify /path/to/repo commits_result.json
```

## 数据格式

`commits.json` 每行一条：

```json
{"id": "6a5c2d...", "author": {"email": "lpeng@infervision.com", "name": "lpeng"}, "date": "2026-04-28 11:01:46+08:00", "message": "fix: 修改接口传参"}
```

## 注意事项

- 导入会**重写 Git 历史**，操作前务必备份仓库
- 时间分配按记录顺序：第 1 条 = 开始时间，最后 1 条 = 结束时间
- 界面预置了常见清洗规则（删除 `See merge request`、`Merge branch`、`fix TH-xxxx` 等），可按需增删
