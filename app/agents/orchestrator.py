"""Orchestrator：并行调度所有专门 Agent，去重汇总结果。"""
import asyncio
import logging

from app.agents.logic_agent import LogicAgent
from app.agents.security_agent import SecurityAgent
from app.agents.type_agent import TypeAgent
from app.models import FileDiff, ReviewIssue, ToolResult

logger = logging.getLogger(__name__)

_AGENTS = [
    LogicAgent(),
    SecurityAgent(),
    TypeAgent(),
]


async def run_agents(
    files: list[FileDiff],
    tool_results: dict[str, ToolResult],
) -> tuple[list[ReviewIssue], str]:
    """
    并行运行所有 Agent，汇总去重后返回 (issues, agents_summary)。
    单个 Agent 失败不影响其他 Agent。
    """
    tasks = [agent.run(files, tool_results) for agent in _AGENTS]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    all_issues: list[ReviewIssue] = []
    summaries: list[str] = []

    for agent, result in zip(_AGENTS, results):
        if isinstance(result, Exception):
            logger.warning("Agent %s raised exception: %s", agent.name, result)
            continue
        issues, summary = result
        all_issues.extend(issues)
        if summary:
            summaries.append(f"[{agent.name}] {summary}")
        logger.info("Agent %s contributed %d issues", agent.name, len(issues))

    # 去重：相同文件+行号+category 只保留置信度最高的一条
    deduped = _dedup_issues(all_issues)
    agents_summary = "\n".join(summaries)

    logger.info(
        "Orchestrator done: %d raw issues → %d after dedup",
        len(all_issues), len(deduped),
    )
    return deduped, agents_summary


def _dedup_issues(issues: list[ReviewIssue]) -> list[ReviewIssue]:
    """
    按 (file, line, category) 去重，保留置信度最高的那条。
    保持原始顺序（按置信度倒序）。
    """
    seen: dict[tuple, ReviewIssue] = {}
    for issue in issues:
        key = (issue.file, issue.line, issue.category.lower())
        if key not in seen or issue.confidence > seen[key].confidence:
            seen[key] = issue

    # 按置信度倒序返回
    return sorted(seen.values(), key=lambda i: i.confidence, reverse=True)
