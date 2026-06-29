"""
可观测性模块：记录每次 Review 的关键指标到结构化日志。

记录内容：
  - 各阶段耗时（fetch_diff / run_tools / retrieve_guidelines / run_agents / llm_review / post_comment）
  - Token 消耗（prompt_tokens / completion_tokens）
  - 问题数量（block / suggest）
  - RAG 命中数
  - Workflow 最终状态（completed / failed）

日志格式：JSON，每次 Review 一行，方便接入 ELK / Datadog / 自定义 dashboard。
"""
import json
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, asdict
from typing import AsyncIterator

logger = logging.getLogger(__name__)


@dataclass
class StageTimer:
    name: str
    start: float = field(default_factory=time.time)
    elapsed_ms: int = 0

    def stop(self) -> int:
        self.elapsed_ms = int((time.time() - self.start) * 1000)
        return self.elapsed_ms


@dataclass
class ReviewMetrics:
    run_id: str
    repo: str
    pr_number: int
    head_sha: str

    # 各阶段耗时（ms）
    stage_fetch_diff_ms: int = 0
    stage_run_tools_ms: int = 0
    stage_retrieve_guidelines_ms: int = 0
    stage_run_agents_ms: int = 0
    stage_llm_review_ms: int = 0
    stage_post_comment_ms: int = 0
    total_ms: int = 0

    # 结果指标
    files_reviewed: int = 0
    files_skipped: int = 0
    rag_chunks: int = 0
    agent_issues: int = 0
    block_issues: int = 0
    suggest_issues: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    # 最终状态
    status: str = "unknown"
    error: str = ""

    def emit(self) -> None:
        """输出结构化日志，一行 JSON。"""
        data = asdict(self)
        logger.info("REVIEW_METRICS %s", json.dumps(data, ensure_ascii=False))


# 全局指标注册表，key = run_id
_registry: dict[str, ReviewMetrics] = {}


def init_metrics(run_id: str, repo: str, pr_number: int, head_sha: str) -> ReviewMetrics:
    m = ReviewMetrics(run_id=run_id, repo=repo, pr_number=pr_number, head_sha=head_sha)
    _registry[run_id] = m
    return m


def get_metrics(run_id: str) -> ReviewMetrics | None:
    return _registry.get(run_id)


def finish_metrics(run_id: str, total_start: float) -> None:
    m = _registry.get(run_id)
    if not m:
        return
    m.total_ms = int((time.time() - total_start) * 1000)
    m.emit()
    _registry.pop(run_id, None)


@asynccontextmanager
async def timed_stage(run_id: str, stage: str) -> AsyncIterator[None]:
    """用法：async with timed_stage(run_id, 'fetch_diff'): ..."""
    m = _registry.get(run_id)
    start = time.time()
    try:
        yield
    finally:
        elapsed = int((time.time() - start) * 1000)
        if m:
            setattr(m, f"stage_{stage}_ms", elapsed)
        logger.debug("stage=%s run_id=%s elapsed=%dms", stage, run_id, elapsed)
