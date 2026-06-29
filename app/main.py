"""FastAPI 入口：接收 GitHub Webhook，触发 PR Review Workflow。"""
import hashlib
import hmac
import logging
import uuid
from datetime import UTC, datetime

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from app.config import settings
from app.models import PREventPayload, WorkflowState
from app.observability import _registry as _metrics_registry
from app.rag.store import build_index
from app.workflow.runner import run_workflow

logging.basicConfig(level=settings.log_level)
logger = logging.getLogger(__name__)

app = FastAPI(title="PR Review Agent", version="1.0.0")


@app.on_event("startup")
async def startup():
    """启动时建立 RAG 索引（幂等，已存在的 chunk 自动跳过）。"""
    import asyncio
    loop = asyncio.get_event_loop()
    added = await loop.run_in_executor(None, build_index)
    logger.info("RAG index ready, %d new chunks added", added)


def _verify_signature(payload: bytes, signature_header: str | None) -> None:
    if not settings.github_webhook_secret:
        return

    if not signature_header or not signature_header.startswith("sha256="):
        raise HTTPException(status_code=401, detail="Missing webhook signature")

    expected = hmac.new(
        settings.github_webhook_secret.encode(),
        payload,
        hashlib.sha256,
    ).hexdigest()

    received = signature_header.removeprefix("sha256=")
    if not hmac.compare_digest(expected, received):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")


@app.post("/webhook/github")
async def github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_github_event: str = Header(default=""),
    x_hub_signature_256: str = Header(default=""),
):
    payload_bytes = await request.body()
    _verify_signature(payload_bytes, x_hub_signature_256)

    if x_github_event != "pull_request":
        return {"status": "ignored", "event": x_github_event}

    data = __import__("json").loads(payload_bytes)
    action = data.get("action", "")
    if action not in ("opened", "synchronize", "reopened"):
        return {"status": "ignored", "action": action}

    pr = data["pull_request"]
    event = PREventPayload(
        repo_full_name=data["repository"]["full_name"],
        pr_number=pr["number"],
        pr_title=pr["title"],
        head_sha=pr["head"]["sha"],
        base_sha=pr["base"]["sha"],
        pr_url=pr["html_url"],
    )

    run_id = str(uuid.uuid4())
    state = WorkflowState(
        run_id=run_id,
        pr_event=event,
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )

    background_tasks.add_task(run_workflow, state)
    logger.info("Workflow started run_id=%s pr=%s#%s", run_id, event.repo_full_name, event.pr_number)

    return {"status": "accepted", "run_id": run_id}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics")
def metrics():
    """返回当前正在运行的 Workflow 指标快照。"""
    running = []
    for run_id, m in _metrics_registry.items():
        running.append({
            "run_id": run_id,
            "repo": m.repo,
            "pr_number": m.pr_number,
            "status": m.status,
        })
    return {
        "service": "pr-review-agent",
        "version": "1.0.0",
        "running_workflows": len(running),
        "workflows": running,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8081, reload=True)
