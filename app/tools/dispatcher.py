"""工具调度器：根据 diff 文件类型决定调用哪些工具，并行执行。"""
import asyncio
import logging

from app.models import DiffCategory, FileDiff, ToolResult
from app.tools.complexity import run_complexity_check
from app.tools.eslint import run_eslint
from app.tools.pattern import run_pattern_check

logger = logging.getLogger(__name__)

# 各文件类型对应应该运行的工具集
# 样式文件不跑复杂度分析；测试文件不跑无障碍检测；配置文件只跑 pattern 检查
_CATEGORY_TOOLS: dict[DiffCategory, list[str]] = {
    DiffCategory.UI_COMPONENT:   ["eslint", "complexity", "pattern"],
    DiffCategory.BUSINESS_LOGIC: ["eslint", "complexity"],
    DiffCategory.UTILITY:        ["eslint", "complexity"],
    DiffCategory.STYLE:          ["pattern"],
    DiffCategory.CONFIG:         ["pattern"],
    DiffCategory.TEST:           ["eslint"],
    DiffCategory.OTHER:          ["eslint"],
}


def _tools_needed(files: list[FileDiff]) -> set[str]:
    """根据文件类型集合，汇总需要运行的工具集合。"""
    needed: set[str] = set()
    for f in files:
        needed.update(_CATEGORY_TOOLS.get(f.category, ["eslint"]))
    return needed


async def dispatch_tools(files: list[FileDiff]) -> dict[str, ToolResult]:
    """
    根据 diff 内容决定运行哪些工具，并行执行，返回各工具结果。
    单个工具失败不影响其他工具，结果里会标记 success=False。
    """
    needed = _tools_needed(files)
    logger.info("dispatching tools=%s for %d files", needed, len(files))

    tasks: dict[str, asyncio.Task] = {}

    if "eslint" in needed:
        tasks["eslint"] = asyncio.create_task(run_eslint(files))
    if "complexity" in needed:
        tasks["complexity"] = asyncio.create_task(run_complexity_check(files))
    if "pattern" in needed:
        tasks["pattern"] = asyncio.create_task(run_pattern_check(files))

    results: dict[str, ToolResult] = {}
    for tool_name, task in tasks.items():
        try:
            results[tool_name] = await task
        except Exception as exc:
            logger.warning("tool=%s failed: %s", tool_name, exc)
            results[tool_name] = ToolResult(
                tool_name=tool_name,
                success=False,
                error=str(exc),
            )

    return results
