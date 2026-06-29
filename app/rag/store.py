"""RAG 知识库：ChromaDB + Ollama nomic-embed-text。

职责：
1. 启动时把 docs/guidelines/ 下的 Markdown 文档按段落切割并入库
2. 评审时按变更文件类型检索相关规范片段，注入 LLM prompt
"""
import hashlib
import logging
import os
from pathlib import Path

import chromadb
from chromadb.config import Settings
import ollama

logger = logging.getLogger(__name__)

# ChromaDB 持久化目录（开发环境放项目内，生产环境挂载外部卷）
_CHROMA_PATH = Path(__file__).parent.parent.parent / ".chroma"
_COLLECTION_NAME = "team_guidelines"
_GUIDELINES_DIR = Path(__file__).parent.parent.parent / "docs" / "guidelines"

# 段落切割：按双换行分段，每段最少 50 字符
_MIN_CHUNK_LEN = 50
# 单次检索返回的最大片段数
_TOP_K = 3


def _embed(texts: list[str]) -> list[list[float]]:
    """调用本地 Ollama nomic-embed-text 生成嵌入向量。"""
    result = ollama.embed(model="nomic-embed-text", input=texts)
    return result.embeddings


def _chunk_markdown(text: str, source: str) -> list[dict]:
    """将 Markdown 文本按段落切割，返回带 metadata 的 chunk 列表。"""
    chunks = []
    paragraphs = text.split("\n\n")
    for para in paragraphs:
        para = para.strip()
        if len(para) < _MIN_CHUNK_LEN:
            continue
        # 用内容 hash 作为稳定 ID，避免重复入库
        chunk_id = hashlib.md5(f"{source}:{para}".encode()).hexdigest()
        chunks.append({
            "id": chunk_id,
            "text": para,
            "source": source,
        })
    return chunks


def _get_collection() -> chromadb.Collection:
    """获取（或创建）ChromaDB collection，使用持久化存储。"""
    client = chromadb.PersistentClient(
        path=str(_CHROMA_PATH),
        settings=Settings(anonymized_telemetry=False),
    )
    return client.get_or_create_collection(
        name=_COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def build_index() -> int:
    """
    扫描 docs/guidelines/ 下所有 .md 文件，切割后入库。
    已存在的 chunk（相同 ID）自动跳过，幂等操作。
    返回本次新增的 chunk 数量。
    """
    if not _GUIDELINES_DIR.exists():
        logger.warning("Guidelines dir not found: %s", _GUIDELINES_DIR)
        return 0

    collection = _get_collection()
    md_files = list(_GUIDELINES_DIR.glob("*.md"))
    if not md_files:
        logger.warning("No markdown files found in %s", _GUIDELINES_DIR)
        return 0

    all_chunks: list[dict] = []
    for md_file in md_files:
        text = md_file.read_text(encoding="utf-8")
        chunks = _chunk_markdown(text, source=md_file.stem)
        all_chunks.extend(chunks)
        logger.debug("Parsed %s → %d chunks", md_file.name, len(chunks))

    if not all_chunks:
        return 0

    # 过滤已存在的 chunk（幂等）
    existing_ids = set(collection.get(ids=[c["id"] for c in all_chunks])["ids"])
    new_chunks = [c for c in all_chunks if c["id"] not in existing_ids]

    if not new_chunks:
        logger.info("RAG index up-to-date, no new chunks")
        return 0

    # 批量生成 embedding
    texts = [c["text"] for c in new_chunks]
    logger.info("Embedding %d new chunks...", len(new_chunks))
    embeddings = _embed(texts)

    collection.add(
        ids=[c["id"] for c in new_chunks],
        embeddings=embeddings,
        documents=texts,
        metadatas=[{"source": c["source"]} for c in new_chunks],
    )
    logger.info("RAG index built: %d chunks added", len(new_chunks))
    return len(new_chunks)


def retrieve(query: str, sources: list[str] | None = None) -> list[dict]:
    """
    检索与 query 最相关的规范片段。

    Args:
        query: 检索语句，通常是文件类型 + 关键问题描述
        sources: 限定只检索哪些规范文档（如 ["typescript", "react-hooks"]），
                 None 表示全库检索

    Returns:
        list of {"text": str, "source": str, "distance": float}
    """
    collection = _get_collection()
    if collection.count() == 0:
        logger.warning("RAG collection is empty, skipping retrieval")
        return []

    query_embedding = _embed([query])[0]

    where = {"source": {"$in": sources}} if sources else None
    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=min(_TOP_K, collection.count()),
        where=where,
        include=["documents", "metadatas", "distances"],
    )

    chunks = []
    for doc, meta, dist in zip(
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
    ):
        chunks.append({
            "text": doc,
            "source": meta["source"],
            "distance": round(dist, 4),
        })

    logger.debug("RAG retrieved %d chunks for query: %s", len(chunks), query[:60])
    return chunks
