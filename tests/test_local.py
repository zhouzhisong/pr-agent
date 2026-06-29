"""
本地集成测试：模拟 GitHub Webhook 请求，测试完整 Workflow。
不需要真实 GitHub 仓库，直接把 mock payload 发给本地服务。

运行前：
  1. cp .env.example .env  并填入 OPENAI_API_KEY
  2. 启动 Redis：redis-server
  3. 启动服务：python3 -m uvicorn app.main:app --port 8080
  4. 另开终端运行此脚本：python3 tests/test_local.py
"""
import hashlib
import hmac
import json
import sys
import time

import httpx

# ---------- Mock PR Webhook Payload ----------
# 模拟一个包含常见前端问题的 PR

MOCK_PAYLOAD = {
    "action": "opened",
    "number": 42,
    "pull_request": {
        "number": 42,
        "title": "feat: add user profile page",
        "html_url": "https://github.com/mock/repo/pull/42",
        "head": {"sha": "abc1234567890"},
        "base": {"sha": "def0987654321"},
    },
    "repository": {
        "full_name": "mock-owner/mock-repo",
    },
}

# ---------- 模拟 GitHub diff 响应 ----------
# 在 tests/mock_github.py 里拦截 httpx 请求（见下方说明）

SERVICE_URL = "http://localhost:8080"
WEBHOOK_SECRET = "test-secret"  # 和 .env 里的 GITHUB_WEBHOOK_SECRET 对应


def _sign(payload: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


def send_webhook():
    payload = json.dumps(MOCK_PAYLOAD).encode()
    signature = _sign(payload, WEBHOOK_SECRET)

    print("→ Sending webhook to", SERVICE_URL)
    resp = httpx.post(
        f"{SERVICE_URL}/webhook/github",
        content=payload,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": signature,
        },
        timeout=10,
    )
    print(f"← Status: {resp.status_code}")
    data = resp.json()
    print(f"← Response: {json.dumps(data, indent=2)}")
    return data.get("run_id")


def check_health():
    try:
        resp = httpx.get(f"{SERVICE_URL}/health", timeout=3)
        return resp.status_code == 200
    except Exception:
        return False


if __name__ == "__main__":
    print("Checking service health...")
    if not check_health():
        print("ERROR: Service not running. Start it with:")
        print("  python3 -m uvicorn app.main:app --port 8080 --reload")
        sys.exit(1)

    print("Service is up.\n")
    run_id = send_webhook()

    if run_id:
        print(f"\nWorkflow started! run_id={run_id}")
        print("Watch the service logs to see the 4-stage workflow execute.")
        print("\nTo check Redis state:")
        print(f"  redis-cli get 'pr_agent:workflow:{run_id}'")
