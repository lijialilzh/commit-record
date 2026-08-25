#!/bin/bash
# 医疗器械-电子记录维护平台 启动脚本
# 支持通过环境变量配置，默认监听 0.0.0.0:5001（可通过服务器 IP 访问）
#
# 可选环境变量：
#   HOST          监听地址，默认 0.0.0.0（允许外部访问）
#   PORT          监听端口，默认 5001
#   LOGIN_USER    登录账号，默认 master
#   LOGIN_PASSWORD 登录密码，默认 Tuixiang2026
#   SECRET_KEY    session 签名密钥，默认内置值
#
# 用法：
#   ./start.sh                          # 使用默认配置启动
#   PORT=8080 ./start.sh                # 指定端口
#   LOGIN_PASSWORD=xxx ./start.sh       # 指定密码

cd "$(dirname "$0")"

# 优先使用虚拟环境，不存在则用系统 python3
if [ -x ".venv/bin/python" ]; then
    PY=".venv/bin/python"
else
    PY="python3"
fi

echo "启动 医疗器械-电子记录维护平台 ..."
echo "  监听地址: ${HOST:-0.0.0.0}"
echo "  监听端口: ${PORT:-5001}"
echo "  登录账号: ${LOGIN_USER:-master}"
echo ""
exec "$PY" app.py
