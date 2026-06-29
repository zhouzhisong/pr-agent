"""Diff 发送 LLM 前的 Secret 遮蔽模块。

在 diff 内容离开本地、进入任何 LLM 调用之前，把常见的 Secret pattern
替换为占位符，防止密钥/Token 泄漏到云端模型日志。
"""
import re
from app.models import FileDiff

# 每条规则：(pattern, replacement, label)
# label 仅用于日志，不写入替换结果
_RULES: list[tuple[re.Pattern, str]] = [
    # OpenAI / Anthropic style keys
    (re.compile(r'\bsk-[A-Za-z0-9\-_]{20,}'), "***OPENAI_KEY***"),
    # GitHub tokens: ghp_ / gho_ / ghs_ / ghr_ / github_pat_
    (re.compile(r'\b(?:ghp|gho|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}'), "***GH_TOKEN***"),
    # AWS access key IDs
    (re.compile(r'\bAKIA[0-9A-Z]{16}\b'), "***AWS_KEY_ID***"),
    # AWS secret — 40 char base64-ish after common assignment patterns
    (re.compile(r'(?i)aws[_\-]?secret[_\-]?access[_\-]?key\s*[=:]\s*["\']?[A-Za-z0-9+/]{40}["\']?'), "aws_secret_access_key=***AWS_SECRET***"),
    # Generic high-entropy assignments: key/secret/token/password = "..."
    (re.compile(r'(?i)(?:api[_\-]?key|secret[_\-]?key|access[_\-]?token|auth[_\-]?token|password|passwd|private[_\-]?key)\s*[=:]\s*["\']?[A-Za-z0-9+/\-_]{16,}["\']?'), r"***REDACTED***"),
    # Bearer tokens in Authorization headers
    (re.compile(r'(?i)(Authorization\s*[=:]\s*["\']?Bearer\s+)[A-Za-z0-9\-_\.]{20,}(["\']?)'), r'\1***BEARER_TOKEN***\2'),
    # Hex secrets: 32-64 lowercase hex chars (common for HMAC/DB passwords)
    (re.compile(r'\b[0-9a-f]{32,64}\b'), "***HEX_SECRET***"),
]

# 跳过扫描的文件扩展名（二进制/锁文件，不含 secret 值）
_SKIP_EXTENSIONS = {".lock", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
                    ".woff", ".woff2", ".ttf", ".eot", ".pdf", ".zip"}


def _should_scan(filename: str) -> bool:
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return suffix not in _SKIP_EXTENSIONS


def sanitize_patch(patch: str) -> tuple[str, int]:
    """遮蔽 patch 中的 secret，返回 (sanitized_patch, redaction_count)。"""
    count = 0
    for pattern, replacement in _RULES:
        new_patch, n = pattern.subn(replacement, patch)
        patch = new_patch
        count += n
    return patch, count


def sanitize_files(files: list[FileDiff]) -> tuple[list[FileDiff], int]:
    """对所有 FileDiff 的 patch 字段做 secret 遮蔽，返回新列表和总遮蔽次数。"""
    result: list[FileDiff] = []
    total = 0
    for f in files:
        if not _should_scan(f.filename) or not f.patch:
            result.append(f)
            continue
        sanitized, n = sanitize_patch(f.patch)
        total += n
        if n > 0:
            result.append(f.model_copy(update={"patch": sanitized}))
        else:
            result.append(f)
    return result, total
