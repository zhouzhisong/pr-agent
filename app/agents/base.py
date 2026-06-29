"""Agent 基类：定义统一接口，每个专门 Agent 继承并实现 _system_prompt 和 _guideline_sources。"""
import json
import logging
from abc import ABC, abstractmethod

from openai import AsyncOpenAI

from app.config import settings
from app.models import FileDiff, ReviewIssue, Severity, ToolResult
from app.rag.retriever import retrieve_guidelines

logger = logging.getLogger(__name__)

# 每个 Agent 最多返回的问题数，防止单个 Agent 过度输出
_MAX_ISSUES_PER_AGENT = 5


class BaseReviewAgent(ABC):
    """所有专门 Review Agent 的基类。"""

    name: str = "base"

    @property
    @abstractmethod
    def _system_prompt(self) -> str:
        """该 Agent 的专属 system prompt，聚焦单一审查维度。"""

    @property
    @abstractmethod
    def _guideline_sources(self) -> list[str]:
        """该 Agent 只检索哪些规范文档。"""

    def _should_run(self, files: list[FileDiff]) -> bool:
        """根据文件类型决定该 Agent 是否需要运行，默认全量运行。子类可覆盖。"""
        return True

    def _client(self) -> AsyncOpenAI:
        return AsyncOpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
        )

    def _build_prompt(
        self,
        files: list[FileDiff],
        tool_results: dict[str, ToolResult],
        guidelines: list[dict],
    ) -> str:
        lines = ["## 待审查代码"]

        for f in files[:10]:
            if not f.patch:
                continue
            new_lines = [
                line[1:]
                for line in f.patch.splitlines()
                if line.startswith("+") and not line.startswith("+++")
            ]
            if not new_lines:
                continue
            lines.append(f"\n### {f.filename}")
            lines.extend(new_lines[:60])

        if guidelines:
            lines.append("\n## 相关团队规范")
            for g in guidelines:
                lines.append(f"\n[{g['source']}]")
                lines.append(g["text"])

        if tool_results:
            lines.append("\n## 静态工具检测结果（供参考）")
            for tool_name, result in tool_results.items():
                if result.success and result.issues:
                    for issue in result.issues[:10]:
                        loc = f"{issue.file}" + (f":{issue.line}" if issue.line else "")
                        lines.append(f"- [{issue.severity.value}] {loc} {issue.rule}: {issue.message}")

        lines.append(f"""
## 任务
你是专注于【{self.name}】维度的代码审查专家。
只报告与你职责相关的问题，不要越界评审其他维度。
最多报告 {_MAX_ISSUES_PER_AGENT} 个最重要的问题。
没有发现问题时返回空 issues 列表。

请严格以如下 JSON 格式返回：
{{
  "issues": [
    {{
      "file": "文件路径",
      "line": null,
      "severity": "block 或 suggest",
      "confidence": 0.8,
      "category": "问题类型",
      "message": "问题描述",
      "suggestion": "修改建议"
    }}
  ],
  "summary": "一句话总结你发现的问题"
}}""")

        return "\n".join(lines)

    async def run(
        self,
        files: list[FileDiff],
        tool_results: dict[str, ToolResult],
    ) -> tuple[list[ReviewIssue], str]:
        """
        运行该 Agent，返回 (issues, summary)。
        RAG 检索失败或 LLM 失败时返回空列表，不阻断主流程。
        """
        if not self._should_run(files):
            logger.debug("Agent %s skipped for current file set", self.name)
            return [], ""

        # RAG 检索（同步调用，已在调用方放入线程池）
        try:
            guidelines = retrieve_guidelines_for_sources(files, self._guideline_sources)
        except Exception as e:
            logger.warning("Agent %s RAG failed: %s", self.name, e)
            guidelines = []

        prompt = self._build_prompt(files, tool_results, guidelines)

        try:
            client = self._client()
            response = await client.chat.completions.create(
                model=settings.model,
                messages=[
                    {"role": "system", "content": self._system_prompt},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
            )
            raw = json.loads(response.choices[0].message.content)
            issues = _parse_issues(raw.get("issues", []))
            summary = raw.get("summary", "")
            logger.info("Agent %s done: %d issues", self.name, len(issues))
            return issues, summary
        except Exception as e:
            logger.warning("Agent %s LLM failed: %s", self.name, e)
            return [], ""


def retrieve_guidelines_for_sources(files: list[FileDiff], sources: list[str]) -> list[dict]:
    """按指定 sources 检索规范，复用 retriever 的查询构建逻辑。"""
    from app.rag.store import retrieve
    from app.rag.retriever import _build_query
    if not sources:
        return []
    query = _build_query(files)
    results = retrieve(query, sources=sources)
    return [r for r in results if r["distance"] <= 0.5]


def _parse_issues(raw_list: list) -> list[ReviewIssue]:
    issues = []
    for raw in raw_list:
        try:
            issues.append(ReviewIssue(
                file=raw.get("file", "unknown"),
                line=raw.get("line"),
                severity=Severity(raw.get("severity", "suggest")),
                confidence=float(raw.get("confidence", 0.5)),
                category=raw.get("category", "general"),
                message=raw.get("message", ""),
                suggestion=raw.get("suggestion", ""),
            ))
        except Exception as e:
            logger.warning("Skipping malformed issue: %s — %s", raw, e)
    return issues
