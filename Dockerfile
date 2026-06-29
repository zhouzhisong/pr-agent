FROM python:3.13-slim

WORKDIR /app

# 安装系统依赖（chromadb 需要）
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# 先复制依赖文件，利用 Docker 层缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制项目代码
COPY app/ ./app/
COPY docs/ ./docs/

# ChromaDB 持久化目录
RUN mkdir -p /app/.chroma

# 非 root 用户运行
RUN adduser --disabled-password --gecos "" appuser && chown -R appuser /app
USER appuser

EXPOSE 8081

# 启动时先建 RAG 索引，再启动服务
CMD ["sh", "-c", "python3 -c 'from app.rag.store import build_index; build_index()' && uvicorn app.main:app --host 0.0.0.0 --port 8081"]
