"""RAG 检索器：根据变更文件的类型和内容，决定检索哪些规范文档。"""
import logging

from app.models import DiffCategory, FileDiff
from app.rag.store import retrieve

logger = logging.getLogger(__name__)

# 文件类型 → 优先检索的规范文档
_CATEGORY_SOURCES: dict[DiffCategory, list[str]] = {
    DiffCategory.UI_COMPONENT:   ["react-hooks", "performance", "error-handling", "typescript", "security"],
    DiffCategory.BUSINESS_LOGIC: ["react-hooks", "error-handling", "typescript", "security"],
    DiffCategory.UTILITY:        ["typescript", "error-handling"],
    DiffCategory.CONFIG:         ["security"],
    DiffCategory.STYLE:          [],
    DiffCategory.TEST:           ["error-handling", "typescript"],
    DiffCategory.OTHER:          ["typescript", "error-handling"],
}


def _build_query(files: list[FileDiff]) -> str:
    """
    根据变更文件构建检索语句。
    把文件类型、文件名关键词、新增代码摘要拼成自然语言查询，
    让 embedding 检索更精准。
    """
    categories = {f.category.value for f in files}
    filenames = [f.filename.split("/")[-1] for f in files[:5]]

    # 从 diff 中提取新增行作为代码上下文（最多 20 行）
    code_snippets = []
    for f in files[:3]:
        if not f.patch:
            continue
        new_lines = [
            line[1:].strip()
            for line in f.patch.splitlines()
            if line.startswith("+") and not line.startswith("+++") and line[1:].strip()
        ]
        code_snippets.extend(new_lines[:7])

    parts = [
        f"变更文件类型: {', '.join(categories)}",
        f"文件名: {', '.join(filenames)}",
    ]
    if code_snippets:
        parts.append(f"代码片段: {' '.join(code_snippets[:20])}")

    return " | ".join(parts)


def _collect_sources(files: list[FileDiff]) -> list[str]:
    """合并所有变更文件需要检索的规范文档，去重保序。"""
    seen: set[str] = set()
    sources: list[str] = []
    for f in files:
        for s in _CATEGORY_SOURCES.get(f.category, []):
            if s not in seen:
                seen.add(s)
                sources.append(s)
    return sources


def retrieve_guidelines(files: list[FileDiff]) -> list[dict]:
    """
    根据变更文件检索相关规范片段。

    Args:
        files: 本次 PR 变更的文件列表

    Returns:
        list of {"text": str, "source": str, "distance": float}
        距离超过 0.5 的结果视为不相关，自动过滤
    """
    if not files:
        return []

    sources = _collect_sources(files)
    if not sources:
        logger.debug("No guideline sources for current file categories, skipping RAG")
        return []

    query = _build_query(files)
    logger.info("RAG query: %s", query[:120])

    results = retrieve(query, sources=sources)

    # 过滤相关性过低的结果（cosine distance > 0.5 基本不相关）
    filtered = [r for r in results if r["distance"] <= 0.5]
    logger.info("RAG retrieved %d relevant chunks (filtered from %d)", len(filtered), len(results))
    return filtered
