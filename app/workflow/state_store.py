"""Redis 状态存储：持久化 Workflow 中间状态，支持断点重跑。

开发环境（REDIS_URL=fakeredis）自动使用 fakeredis，无需启动真实 Redis。
生产环境配置真实 REDIS_URL 即可，代码无需修改。
"""
import logging

import redis.asyncio as aioredis

from app.config import settings
from app.models import WorkflowState, WorkflowStatus

logger = logging.getLogger(__name__)

# TTL 设 48 小时，PR Review 周期内足够，不会无限占用内存
_TTL_SECONDS = 48 * 3600
_KEY_PREFIX = "pr_agent:workflow:"

# 开发用 fakeredis 单例（避免每次调用重建）
_fake_client = None


def _key(run_id: str) -> str:
    return f"{_KEY_PREFIX}{run_id}"


async def _get_client() -> aioredis.Redis:
    global _fake_client
    if settings.redis_url == "fakeredis":
        if _fake_client is None:
            import fakeredis.aioredis as fakeredis_async
            _fake_client = fakeredis_async.FakeRedis(decode_responses=True)
        return _fake_client
    return aioredis.from_url(settings.redis_url, decode_responses=True)


async def save_state(state: WorkflowState) -> None:
    client = await _get_client()
    await client.set(_key(state.run_id), state.model_dump_json(), ex=_TTL_SECONDS)


async def load_state(run_id: str) -> WorkflowState | None:
    client = await _get_client()
    raw = await client.get(_key(run_id))
    if not raw:
        return None
    return WorkflowState.model_validate_json(raw)


async def mark_stage_done(state: WorkflowState, stage: str) -> WorkflowState:
    """标记某阶段完成并持久化，方便重跑时跳过已完成步骤。"""
    state.stages_done[stage] = True
    await save_state(state)
    logger.debug("run_id=%s stage=%s done", state.run_id, stage)
    return state


async def mark_failed(state: WorkflowState, error: str) -> WorkflowState:
    state.status = WorkflowStatus.FAILED
    state.error = error
    await save_state(state)
    logger.error("run_id=%s failed: %s", state.run_id, error)
    return state
