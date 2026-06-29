"""LLM 评审模块：Function Calling 工具定义 + 两阶段 LLM 调用。"""
import json
import logging

from openai import AsyncOpenAI

from app.config import settings
from app.models import (
    FileDiff,
    PREventPayload,
    ReviewIssue,
    ReviewReport,
    Severity,
    ToolResult,
)

logger = logging.getLogger(__name__)

# ---------- Function Calling 工具定义 ----------
# LLM 会根据 diff 内容自主决定调用哪些工具，而非全量执行

_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "report_issues",
            "description": (
                "汇报发现的代码问题列表。"
                "severity=block 表示建议合并前修复，suggest 表示优化建议。"
                "confidence 是你对这条意见的置信度（0.0-1.0）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "issues": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "file":       {"type": "string"},
                                "line":       {"type": ["integer", "null"]},
                                "severity":   {"type": "string", "enum": ["block", "suggest", "pass"]},
                                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                                "category":   {"type": "string"},
                                "message":    {"type": "string"},
                                "suggestion": {"type": "string"},
                            },
                            "required": ["file", "severity", "confidence", "category", "message", "suggestion"],
                        },
                    },
                    "summary": {
                        "type": "string",
                        "description": "对整个 PR 的整体评价，3-4句话，给代码作者看的",
                    },
                    "tools_called": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "本次评审重点参考了哪些工具的结果",
                    },
                },
                "required": ["issues", "summary", "tools_called"],
            },
        },
    }
]


def _client() -> AsyncOpenAI:
    return AsyncOpenAI(
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
    )


# 自动生成文件不值得分析
_SKIP_PATTERNS = (
    "pnpm-lock.yaml", "package-lock.json", "yarn.lock",
    ".min.js", ".min.css", "dist/", "build/", "__generated__",
    ".d.ts",
)


def _should_skip(filename: str) -> bool:
    return any(p in filename for p in _SKIP_PATTERNS)


def _infer_pr_intent(title: str) -> str:
    """根据 PR 标题推断意图，给 LLM 提供上下文，减少误报。"""
    title_lower = title.lower()
    if any(k in title_lower for k in ("fix", "bug", "修复", "hotfix")):
        return "这是一个 bug 修复 PR，重点关注修复逻辑是否正确，不要对修复方式本身提出风格建议。"
    if any(k in title_lower for k in ("refactor", "重构", "cleanup", "clean")):
        return "这是一个重构 PR，作者在主动改善代码质量，不要重复指出已经被修复的问题。"
    if any(k in title_lower for k in ("chore", "deps", "upgrade", "bump")):
        return "这是一个依赖或配置更新 PR，只关注安全风险，不做代码风格评审。"
    if any(k in title_lower for k in ("test", "spec", "测试")):
        return "这是一个测试 PR，重点关注测试覆盖是否充分，不对测试代码做严格风格要求。"
    if any(k in title_lower for k in ("feat", "feature", "新增", "add")):
        return "这是一个新功能 PR，重点关注错误处理、边界条件和安全问题。"
    return "请综合判断 PR 意图后给出评审意见。"


def build_review_prompt(
    pr_event: PREventPayload,
    diff_files: list[FileDiff],
    tool_results: dict[str, ToolResult],
    guidelines: list[dict] | None = None,
    agent_issues: list[ReviewIssue] | None = None,
) -> str:
    """构建发给 LLM 的 Review Prompt。"""

    # 过滤自动生成文件
    reviewable_files = [f for f in diff_files if not _should_skip(f.filename)]
    skipped = len(diff_files) - len(reviewable_files)

    lines = [
        f"## PR 信息",
        f"标题: {pr_event.pr_title}",
        f"仓库: {pr_event.repo_full_name}  PR#{pr_event.pr_number}",
        f"链接: {pr_event.pr_url}",
        "",
        f"## 评审指引",
        _infer_pr_intent(pr_event.pr_title),
        "",
        "**重要规则：**",
        "- 只评审新增的代码行（以 + 开头），不要对删除行（以 - 开头）给意见",
        "- 如果工具报告的问题在代码上下文中明显是误报，请忽略它",
        "- TypeScript 中 catch(e: unknown) 是官方推荐写法，比 any 更安全，不要建议改回 any",
        "- 不要对代码风格偏好（命名、缩进等）给 block 级别意见",
        "- 置信度低于 0.6 的意见设为 suggest，不要设为 block",
        "",
        f"## 变更文件（共 {len(reviewable_files)} 个）",
    ]

    if skipped > 0:
        lines.append(f"（已跳过 {skipped} 个自动生成文件）")

    for f in reviewable_files[:20]:
        lines.append(f"- [{f.category.value}] {f.filename}  +{f.additions}/-{f.deletions}")

    # 注入团队规范（RAG 检索结果）
    if guidelines:
        lines.append("")
        lines.append("## 团队规范（与本次变更相关，评审时优先参考）")
        lines.append("")
        seen_sources: set[str] = set()
        for g in guidelines:
            source = g.get("source", "unknown")
            if source not in seen_sources:
                seen_sources.add(source)
                lines.append(f"### [{source}]")
            lines.append(g["text"])
            lines.append("")

    # 注入专门 Agent 的审查结论
    if agent_issues:
        lines.append("")
        lines.append("## 专项 Agent 审查结论（已按维度审查，请综合判断后输出最终意见）")
        lines.append("")
        for issue in agent_issues:
            loc = f"{issue.file}" + (f":{issue.line}" if issue.line else "")
            lines.append(
                f"- [{issue.severity.value}] [{issue.category}] {loc} "
                f"(confidence={issue.confidence:.0%}): {issue.message}"
            )

    lines.append("")
    lines.append("## 静态工具检测结果")

    total_tool_issues = 0
    for tool_name, result in tool_results.items():
        if not result.success:
            lines.append(f"\n### {tool_name} (执行失败: {result.error})")
            continue
        lines.append(f"\n### {tool_name}")
        if not result.issues:
            lines.append("无问题")
            continue
        for issue in result.issues[:30]:
            loc = f"{issue.file}" + (f":{issue.line}" if issue.line else "")
            lines.append(f"- [{issue.severity.value}] {loc}  {issue.rule}: {issue.message}")
            total_tool_issues += 1

    lines.append("")
    lines.append("## 新增代码内容（仅 + 行）")

    for f in reviewable_files[:10]:
        if not f.patch:
            continue
        new_lines = [
            line[1:]
            for line in f.patch.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ]
        if not new_lines:
            continue
        lines.append(f"\n### {f.filename} （新增 {len(new_lines)} 行）")
        lines.extend(new_lines[:80])

    lines.append("")
    lines.append(
        "## 任务\n"
        "综合以上信息，调用 report_issues 函数给出最终评审意见。\n"
        f"工具共发现 {total_tool_issues} 个潜在问题，专项 Agent 共发现 {len(agent_issues or [])} 个问题。\n"
        "请结合代码上下文判断哪些是真正的问题，过滤误报，对 Agent 结论去重合并。\n"
        "如果代码违反了上方「团队规范」中的条目，必须指出，这是高优先级问题。\n"
        "没有发现真正问题时，直接返回空 issues 列表，summary 写一句正面评价即可。"
    )

    return "\n".join(lines)


_JSON_FALLBACK_SUFFIX = """

请严格以如下 JSON 格式返回，不要输出任何其他内容：
{
  "issues": [
    {
      "file": "文件路径",
      "line": null,
      "severity": "block 或 suggest",
      "confidence": 0.8,
      "category": "问题类型",
      "message": "问题描述",
      "suggestion": "修改建议"
    }
  ],
  "summary": "整体评价，3-4句话",
  "tools_called": ["pattern", "complexity"]
}"""


def _parse_args(args: dict) -> tuple[list[ReviewIssue], str, list[str]]:
    issues = []
    for raw in args.get("issues", []):
        try:
            issues.append(ReviewIssue(
                file=raw["file"],
                line=raw.get("line"),
                severity=Severity(raw.get("severity", "suggest")),
                confidence=float(raw.get("confidence", 0.5)),
                category=raw.get("category", "general"),
                message=raw.get("message", ""),
                suggestion=raw.get("suggestion", ""),
            ))
        except Exception as e:
            logger.warning("Skipping malformed issue: %s — %s", raw, e)
    return issues, args.get("summary", ""), args.get("tools_called", [])


async def _call_with_function_calling(client: AsyncOpenAI, messages: list) -> tuple[dict, dict]:
    """尝试 Function Calling 模式，返回 (args, token_usage)。"""
    response = await client.chat.completions.create(
        model=settings.model,
        messages=messages,
        tools=_TOOLS,
        tool_choice={"type": "function", "function": {"name": "report_issues"}},
        temperature=0.2,
    )
    usage = response.usage
    token_usage = {
        "prompt_tokens": usage.prompt_tokens if usage else 0,
        "completion_tokens": usage.completion_tokens if usage else 0,
    }
    tool_calls = response.choices[0].message.tool_calls
    if not tool_calls:
        raise ValueError("No tool_calls in response")
    args = json.loads(tool_calls[0].function.arguments)
    return args, token_usage


async def _call_with_json_mode(client: AsyncOpenAI, messages: list) -> tuple[dict, dict]:
    """Function Calling 失败时的 fallback：JSON mode。"""
    logger.warning("Falling back to JSON mode")
    # 最后一条 user 消息追加 JSON 格式要求
    fallback_messages = messages[:-1] + [
        {"role": "user", "content": messages[-1]["content"] + _JSON_FALLBACK_SUFFIX}
    ]
    response = await client.chat.completions.create(
        model=settings.model,
        messages=fallback_messages,
        response_format={"type": "json_object"},
        temperature=0.2,
    )
    usage = response.usage
    token_usage = {
        "prompt_tokens": usage.prompt_tokens if usage else 0,
        "completion_tokens": usage.completion_tokens if usage else 0,
    }
    args = json.loads(response.choices[0].message.content)
    return args, token_usage


async def call_llm_review(
    prompt: str,
    pr_number: int,
    repo_full_name: str,
    head_sha: str,
    prefilled_issues: list[ReviewIssue] | None = None,
) -> ReviewReport:
    """调用 LLM 评审，优先 Function Calling，失败自动降级为 JSON mode。
    prefilled_issues 是 multi-agent 已确认的问题，直接合并进最终报告。
    """
    client = _client()
    messages = [
        {
            "role": "system",
            "content": (
                "你是一位经验丰富的前端技术 Lead，正在做代码 Review。\n"
                "你的核心原则：\n"
                "1. 只指出真正有价值的问题，宁可漏报也不要误报\n"
                "2. 区分「会导致 bug 或安全问题」和「只是风格偏好」，前者才值得 block\n"
                "3. 理解 PR 的意图，不要对作者已经主动改善的方向提反向建议\n"
                "4. 对不确定的问题给低置信度（< 0.6），不要强行给出 block 级别意见\n"
                "5. TypeScript 严格模式下的最佳实践（unknown > any，never > any）是正确的，不要质疑"
            ),
        },
        {"role": "user", "content": prompt},
    ]

    try:
        args, token_usage = await _call_with_function_calling(client, messages)
        logger.info("LLM responded via function_calling")
    except Exception as e:
        logger.warning("function_calling failed (%s), retrying with json_mode", e)
        try:
            args, token_usage = await _call_with_json_mode(client, messages)
            logger.info("LLM responded via json_mode fallback")
        except Exception as e2:
            logger.error("Both LLM modes failed: %s", e2)
            # 两种模式都失败时，直接用 agent_issues 作为最终结果
            return ReviewReport(
                pr_number=pr_number,
                repo_full_name=repo_full_name,
                head_sha=head_sha,
                summary="LLM 汇总暂时不可用，以下为专项 Agent 审查结果。",
                issues=prefilled_issues or [],
                tools_called=[],
                token_usage={},
            )

    llm_issues, summary, tools_called = _parse_args(args)

    # 合并 agent_issues 和 LLM issues，按置信度去重
    merged = _merge_issues(prefilled_issues or [], llm_issues)

    logger.info(
        "LLM review done pr=%s#%s agent_issues=%d llm_issues=%d merged=%d tokens=%s",
        repo_full_name, pr_number,
        len(prefilled_issues or []), len(llm_issues), len(merged), token_usage,
    )

    return ReviewReport(
        pr_number=pr_number,
        repo_full_name=repo_full_name,
        head_sha=head_sha,
        summary=summary,
        issues=merged,
        tools_called=tools_called,
        token_usage=token_usage,
    )


def _merge_issues(
    agent_issues: list[ReviewIssue],
    llm_issues: list[ReviewIssue],
) -> list[ReviewIssue]:
    """
    合并 agent_issues 和 llm_issues，去重逻辑：
    相同 (file, line, category) 保留置信度更高的那条。
    Agent 结论优先（置信度相同时保留 agent 的）。
    """
    merged: dict[tuple, ReviewIssue] = {}

    for issue in agent_issues:
        key = (issue.file, issue.line, issue.category.lower())
        merged[key] = issue

    for issue in llm_issues:
        key = (issue.file, issue.line, issue.category.lower())
        if key not in merged or issue.confidence > merged[key].confidence:
            merged[key] = issue

    return sorted(merged.values(), key=lambda i: i.confidence, reverse=True)
