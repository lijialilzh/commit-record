# 医疗器械-电子记录维护平台 Docker 镜像
FROM python:3.11-slim

# 安装系统依赖：ssh/scp/git（后端通过 subprocess 调用它们连接远程服务器）
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        openssh-client \
        git \
        ca-certificates && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先复制依赖文件，利用 Docker 缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制项目文件
COPY . .

# 暴露端口（默认 5001，可通过 PORT 环境变量覆盖）
EXPOSE 5001

# 默认监听 0.0.0.0，允许通过服务器 IP 访问
ENV HOST=0.0.0.0
ENV PORT=5001

CMD ["python", "app.py"]
