"""GitHub API 封装：拉取 PR diff，回写 Review 评论。"""
import asyncio
import httpx
import logging

from app.config import settings
from app.models import DiffCategory, FileDiff

logger = logging.getLogger(__name__)


_HEADERS = {
    "Authorization": f"Bearer {settings.github_token}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}

_BASE = "https://api.github.com"

# 触发重试的 HTTP 状态码
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_MAX_RETRIES = 3
_RETRY_BASE_DELAY = 1.0  # 秒，每次翻倍：1s → 2s → 4s


async def _request_with_retry(
    method: str,
    url: str,
    **kwargs,
) -> httpx.Response:
    """带指数退避重试的 HTTP 请求。429/5xx 自动重试，其余状态码直接 raise。"""
    last_exc: Exception | None = None
    for attempt in range(_MAX_RETRIES):
        try:
            async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
                resp = await client.request(method, url, headers=_HEADERS, **kwargs)

            if resp.status_code not in _RETRYABLE_STATUS:
                resp.raise_for_status()
                return resp

            # 429 时优先读取 Retry-After 头
            retry_after = resp.headers.get("Retry-After")
            delay = float(retry_after) if retry_after else _RETRY_BASE_DELAY * (2 ** attempt)
            logger.warning(
                "GitHub API %s %s → %d, retry %d/%d in %.1fs",
                method, url, resp.status_code, attempt + 1, _MAX_RETRIES, delay,
            )
            await asyncio.sleep(delay)
            last_exc = httpx.HTTPStatusError(
                f"HTTP {resp.status_code}", request=resp.request, response=resp
            )

        except (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError) as exc:
            delay = _RETRY_BASE_DELAY * (2 ** attempt)
            logger.warning(
                "GitHub API %s %s network error (%s), retry %d/%d in %.1fs",
                method, url, exc, attempt + 1, _MAX_RETRIES, delay,
            )
            await asyncio.sleep(delay)
            last_exc = exc

    raise RuntimeError(f"GitHub API failed after {_MAX_RETRIES} retries") from last_exc


def _categorize(filename: str) -> DiffCategory:
    """根据文件路径猜测变更类型，供 LLM 路由决策用。"""
    f = filename.lower()
    if any(f.endswith(ext) for ext in (".css", ".scss", ".less", ".module.css")):
        return DiffCategory.STYLE
    if any(seg in f for seg in ("/test/", "/tests/", ".test.", ".spec.", "__test__")):
        return DiffCategory.TEST
    if any(seg in f for seg in ("/components/", "/views/", "/pages/", ".vue", ".jsx", ".tsx")):
        return DiffCategory.UI_COMPONENT
    if any(seg in f for seg in ("/hooks/", "/store/", "/services/", "/api/")):
        return DiffCategory.BUSINESS_LOGIC
    if any(seg in f for seg in ("/utils/", "/helpers/", "/lib/")):
        return DiffCategory.UTILITY
    if any(f.endswith(ext) for ext in (".json", ".yaml", ".yml", ".env", ".config.js", ".config.ts")):
        return DiffCategory.CONFIG
    return DiffCategory.OTHER


async def fetch_pr_files(repo_full_name: str, pr_number: int) -> list[FileDiff]:
    """拉取 PR 改动的文件列表和 diff 内容。"""
    url = f"{_BASE}/repos/{repo_full_name}/pulls/{pr_number}/files"
    resp = await _request_with_retry("GET", url, params={"per_page": 100})
    raw_files = resp.json()

    logger.info("GitHub returned %d files for PR#%s", len(raw_files), pr_number)
    for f in raw_files:
        logger.debug(
            "  file=%s status=%s +%s -%s patch_len=%s",
            f["filename"], f["status"],
            f.get("additions", 0), f.get("deletions", 0),
            len(f.get("patch", "")),
        )

    files = []
    for f in raw_files:
        files.append(FileDiff(
            filename=f["filename"],
            status=f["status"],
            additions=f.get("additions", 0),
            deletions=f.get("deletions", 0),
            patch=f.get("patch", ""),  # 二进制文件或纯重命名可能没有 patch
            category=_categorize(f["filename"]),
        ))
    return files


_BOT_MARKER = "<!-- pr-agent-review -->"


async def find_bot_comment(repo_full_name: str, pr_number: int) -> int | None:
    """在 PR 评论列表中找到之前由 pr-agent 发的评论，返回 comment_id，没有则返回 None。"""
    url = f"{_BASE}/repos/{repo_full_name}/issues/{pr_number}/comments"
    resp = await _request_with_retry("GET", url, params={"per_page": 100})
    comments = resp.json()

    for comment in comments:
        if _BOT_MARKER in comment.get("body", ""):
            logger.debug("Found existing bot comment id=%s", comment["id"])
            return comment["id"]
    return None


async def upsert_pr_comment(repo_full_name: str, pr_number: int, body: str) -> None:
    """更新已有的 pr-agent 评论；若不存在则新建。避免每次 push 都堆新评论。"""
    marked_body = f"{_BOT_MARKER}\n{body}"

    existing_id = await find_bot_comment(repo_full_name, pr_number)

    if existing_id:
        url = f"{_BASE}/repos/{repo_full_name}/issues/comments/{existing_id}"
        await _request_with_retry("PATCH", url, json={"body": marked_body})
        logger.info("Updated existing bot comment id=%s on PR#%s", existing_id, pr_number)
    else:
        url = f"{_BASE}/repos/{repo_full_name}/issues/{pr_number}/comments"
        await _request_with_retry("POST", url, json={"body": marked_body})
        logger.info("Created new bot comment on PR#%s", pr_number)


async def post_pr_comment(repo_full_name: str, pr_number: int, body: str) -> None:
    """在 PR 的 Issue 评论区发一条汇总 Review 评论。"""
    url = f"{_BASE}/repos/{repo_full_name}/issues/{pr_number}/comments"
    await _request_with_retry("POST", url, json={"body": body})
