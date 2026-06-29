"""Workflow 编排器：六阶段串行执行，每阶段持久化，支持断点重跑。"""
import asyncio
import logging
import time
from datetime import UTC, datetime

from app.agents.orchestrator import run_agents
from app.github.client import fetch_pr_files, upsert_pr_comment
from app.llm.reviewer import build_review_prompt, call_llm_review
from app.models import ReviewIssue, Severity, WorkflowState, WorkflowStatus
from app.observability import finish_metrics, init_metrics, timed_stage
from app.rag.retriever import retrieve_guidelines
from app.security.sanitizer import sanitize_files
from app.tools.dispatcher import dispatch_tools
from app.workflow.comment_formatter import format_comment
from app.workflow.state_store import mark_failed, mark_stage_done, save_state

logger = logging.getLogger(__name__)


async def run_workflow(state: WorkflowState) -> WorkflowState:
    """六阶段 Workflow 主入口。每阶段完成后持久化，已完成的阶段在重跑时自动跳过（幂等）。"""
    state.status = WorkflowStatus.RUNNING
    await save_state(state)

    ev = state.pr_event
    metrics = init_metrics(state.run_id, ev.repo_full_name, ev.pr_number, ev.head_sha)
    total_start = time.time()

    try:
        async with timed_stage(state.run_id, "fetch_diff"):
            state = await _stage_fetch_diff(state)
        async with timed_stage(state.run_id, "run_tools"):
            state = await _stage_run_tools(state)
        async with timed_stage(state.run_id, "retrieve_guidelines"):
            state = await _stage_retrieve_guidelines(state)
        async with timed_stage(state.run_id, "run_agents"):
            state = await _stage_run_agents(state)
        async with timed_stage(state.run_id, "llm_review"):
            state = await _stage_llm_review(state)
        async with timed_stage(state.run_id, "post_comment"):
            state = await _stage_post_comment(state)
    except Exception as exc:
        logger.exception("Workflow failed run_id=%s", state.run_id)
        metrics.status = "failed"
        metrics.error = str(exc)
        finish_metrics(state.run_id, total_start)
        await mark_failed(state, str(exc))
        return state

    # 填充结果指标
    metrics.files_reviewed = len(state.diff_files)
    metrics.files_skipped = len(state.skipped_files)
    metrics.rag_chunks = len(state.guidelines)
    metrics.agent_issues = len(state.agent_issues)
    if state.report:
        metrics.block_issues = sum(
            1 for i in state.report.issues if i.severity == Severity.BLOCK
        )
        metrics.suggest_issues = sum(
            1 for i in state.report.issues if i.severity == Severity.SUGGEST
        )
        metrics.prompt_tokens = state.report.token_usage.get("prompt_tokens", 0)
        metrics.completion_tokens = state.report.token_usage.get("completion_tokens", 0)
    metrics.status = "completed"
    finish_metrics(state.run_id, total_start)

    state.status = WorkflowStatus.COMPLETED
    state.updated_at = datetime.now(UTC).isoformat()
    await save_state(state)
    logger.info("Workflow completed run_id=%s", state.run_id)
    return state


# 单次 Review 最多分析的文件数，超出部分跳过
_MAX_FILES_PER_REVIEW = 30


# ---------- Stage 1：拉取 PR diff ----------

async def _stage_fetch_diff(state: WorkflowState) -> WorkflowState:
    if state.stages_done.get("fetch_diff"):
        logger.debug("run_id=%s skip fetch_diff (already done)", state.run_id)
        return state

    ev = state.pr_event
    logger.info("run_id=%s fetching diff %s#%s", state.run_id, ev.repo_full_name, ev.pr_number)

    files = await fetch_pr_files(ev.repo_full_name, ev.pr_number)
    # 过滤掉没有 diff 内容的文件（二进制、纯重命名）
    reviewable = [f for f in files if f.patch]

    if len(reviewable) > _MAX_FILES_PER_REVIEW:
        state.skipped_files = [f.filename for f in reviewable[_MAX_FILES_PER_REVIEW:]]
        state.diff_files = reviewable[:_MAX_FILES_PER_REVIEW]
        logger.warning(
            "run_id=%s PR has %d files, capped to %d, skipping: %s",
            state.run_id, len(reviewable), _MAX_FILES_PER_REVIEW, state.skipped_files,
        )
    else:
        state.diff_files = reviewable
        state.skipped_files = []

    # Secret 遮蔽：在 diff 进入任何 LLM 调用前过滤敏感信息
    state.diff_files, redacted = sanitize_files(state.diff_files)
    if redacted:
        logger.warning("run_id=%s sanitizer redacted %d secret pattern(s) from diff", state.run_id, redacted)

    return await mark_stage_done(state, "fetch_diff")


# ---------- Stage 2：工具层并行执行 ----------

async def _stage_run_tools(state: WorkflowState) -> WorkflowState:
    if state.stages_done.get("run_tools"):
        return state

    if not state.diff_files:
        logger.info("run_id=%s no diff files, skipping tools", state.run_id)
        return await mark_stage_done(state, "run_tools")

    logger.info("run_id=%s dispatching tools for %d files", state.run_id, len(state.diff_files))
    tool_results = await dispatch_tools(state.diff_files)
    state.tool_results = tool_results

    return await mark_stage_done(state, "run_tools")


# ---------- Stage 2.5：RAG 检索团队规范 ----------

async def _stage_retrieve_guidelines(state: WorkflowState) -> WorkflowState:
    if state.stages_done.get("retrieve_guidelines"):
        return state

    if not state.diff_files:
        return await mark_stage_done(state, "retrieve_guidelines")

    logger.info("run_id=%s retrieving guidelines via RAG", state.run_id)
    try:
        # retrieve_guidelines 是同步调用（chromadb 不支持 async），放线程池避免阻塞
        guidelines = await asyncio.get_event_loop().run_in_executor(
            None, retrieve_guidelines, state.diff_files
        )
        state.guidelines = guidelines
        logger.info("run_id=%s RAG retrieved %d chunks", state.run_id, len(guidelines))
    except Exception as e:
        # RAG 失败不阻断主流程，降级为无规范上下文
        logger.warning("run_id=%s RAG retrieval failed: %s, continuing without guidelines", state.run_id, e)
        state.guidelines = []

    return await mark_stage_done(state, "retrieve_guidelines")


# ---------- Stage 3：Multi-agent 并行审查 ----------

async def _stage_run_agents(state: WorkflowState) -> WorkflowState:
    if state.stages_done.get("run_agents"):
        return state

    if not state.diff_files:
        return await mark_stage_done(state, "run_agents")

    logger.info("run_id=%s running multi-agent review", state.run_id)
    try:
        agent_issues, agents_summary = await run_agents(
            files=state.diff_files,
            tool_results=state.tool_results,
        )
        state.agent_issues = agent_issues
        state.agents_summary = agents_summary
        logger.info("run_id=%s agents done: %d issues", state.run_id, len(agent_issues))
    except Exception as e:
        logger.warning("run_id=%s multi-agent failed: %s, continuing", state.run_id, e)
        state.agent_issues = []
        state.agents_summary = ""

    return await mark_stage_done(state, "run_agents")


# ---------- Stage 4：LLM 汇总评审 ----------

async def _stage_llm_review(state: WorkflowState) -> WorkflowState:
    if state.stages_done.get("llm_review"):
        return state

    logger.info("run_id=%s calling LLM summary review", state.run_id)

    prompt = build_review_prompt(
        pr_event=state.pr_event,
        diff_files=state.diff_files,
        tool_results=state.tool_results,
        guidelines=getattr(state, "guidelines", []),
        agent_issues=getattr(state, "agent_issues", []),
    )
    report = await call_llm_review(
        prompt=prompt,
        pr_number=state.pr_event.pr_number,
        repo_full_name=state.pr_event.repo_full_name,
        head_sha=state.pr_event.head_sha,
        prefilled_issues=getattr(state, "agent_issues", []),
    )
    state.report = report

    return await mark_stage_done(state, "llm_review")


# ---------- Stage 4：回写 GitHub PR 评论 ----------

async def _stage_post_comment(state: WorkflowState) -> WorkflowState:
    if state.stages_done.get("post_comment"):
        return state

    if not state.report:
        logger.warning("run_id=%s no report to post", state.run_id)
        return await mark_stage_done(state, "post_comment")

    comment_body = format_comment(state.report, skipped_files=state.skipped_files)
    await upsert_pr_comment(
        repo_full_name=state.pr_event.repo_full_name,
        pr_number=state.pr_event.pr_number,
        body=comment_body,
    )
    logger.info("run_id=%s upserted comment to PR#%s", state.run_id, state.pr_event.pr_number)

    return await mark_stage_done(state, "post_comment")
