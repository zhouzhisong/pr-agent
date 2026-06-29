from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel


# ---------- Webhook payload ----------

class PREventPayload(BaseModel):
    """GitHub PR 事件的关键字段，从 Webhook 原始 JSON 中提取。"""
    repo_full_name: str   # e.g. "owner/repo"
    pr_number: int
    pr_title: str
    head_sha: str         # PR 最新 commit SHA，用于定位 diff
    base_sha: str         # 目标分支 SHA
    pr_url: str


# ---------- Diff 分析 ----------

class DiffCategory(str, Enum):
    UI_COMPONENT = "ui_component"       # React/Vue 组件
    BUSINESS_LOGIC = "business_logic"   # hooks / store / service
    UTILITY = "utility"                 # 工具函数、helpers
    CONFIG = "config"                   # 配置文件
    STYLE = "style"                     # CSS/SCSS
    TEST = "test"                       # 测试文件
    OTHER = "other"


class FileDiff(BaseModel):
    filename: str
    status: str          # added / modified / removed
    additions: int
    deletions: int
    patch: str           # 实际的 diff 内容
    category: DiffCategory = DiffCategory.OTHER


# ---------- 工具调用结果 ----------

class Severity(str, Enum):
    BLOCK = "block"       # 必须修复，阻断合并
    SUGGEST = "suggest"   # 建议修改，不阻断
    PASS = "pass"         # 通过


class ToolIssue(BaseModel):
    file: str
    line: int | None = None
    rule: str             # 规则 ID，如 "no-console"、"complexity"
    message: str
    severity: Severity


class ToolResult(BaseModel):
    tool_name: str
    success: bool
    issues: list[ToolIssue] = []
    raw_output: str = ""  # 原始输出，供 LLM 汇总时参考
    error: str = ""       # 工具执行失败时的错误信息


# ---------- LLM 分析结果 ----------

class ReviewIssue(BaseModel):
    file: str
    line: int | None = None
    severity: Severity
    confidence: float     # 0.0 - 1.0，LLM 对这条意见的置信度
    category: str         # 问题类型，如 "accessibility"、"error-handling"
    message: str          # 给开发者看的描述
    suggestion: str       # 建议的修改方向


class ReviewReport(BaseModel):
    pr_number: int
    repo_full_name: str
    head_sha: str
    summary: str                      # 整体评价，3-4 句话
    issues: list[ReviewIssue] = []
    tools_called: list[str] = []      # 记录本次实际调用了哪些工具
    token_usage: dict[str, int] = {}  # prompt_tokens / completion_tokens


# ---------- Workflow 状态 ----------

class WorkflowStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    PARTIAL = "partial"   # 部分工具失败，但整体完成了


class WorkflowState(BaseModel):
    """存入 Redis 的 Workflow 完整状态，支持任意节点重跑。"""
    run_id: str
    pr_event: PREventPayload
    status: WorkflowStatus = WorkflowStatus.PENDING
    diff_files: list[FileDiff] = []
    skipped_files: list[str] = []          # 超出文件数限制时被跳过的文件名列表
    tool_results: dict[str, ToolResult] = {}  # key = tool_name
    guidelines: list[dict] = []            # RAG 检索到的规范片段
    agent_issues: list[ReviewIssue] = []   # Multi-agent 审查结果
    agents_summary: str = ""              # 各 Agent 的一句话小结
    report: ReviewReport | None = None
    error: str = ""
    created_at: str = ""
    updated_at: str = ""
    # 记录每个阶段是否完成，方便断点重跑
    stages_done: dict[str, bool] = {
        "fetch_diff": False,
        "run_tools": False,
        "retrieve_guidelines": False,
        "run_agents": False,
        "llm_review": False,
        "post_comment": False,
    }
