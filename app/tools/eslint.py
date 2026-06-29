"""ESLint 静态分析工具：对 diff 中的 JS/TS 文件运行 ESLint。"""
import asyncio
import json
import logging
import os
import tempfile

from app.models import FileDiff, Severity, ToolIssue, ToolResult

logger = logging.getLogger(__name__)

_JS_EXTENSIONS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}


def _is_js_file(filename: str) -> bool:
    _, ext = os.path.splitext(filename)
    return ext.lower() in _JS_EXTENSIONS


def _parse_eslint_output(raw: str, filename: str) -> list[ToolIssue]:
    """解析 ESLint JSON 格式输出为 ToolIssue 列表。"""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []

    issues = []
    for file_result in data:
        for msg in file_result.get("messages", []):
            severity = Severity.BLOCK if msg.get("severity") == 2 else Severity.SUGGEST
            issues.append(ToolIssue(
                file=filename,
                line=msg.get("line"),
                rule=msg.get("ruleId") or "unknown",
                message=msg.get("message", ""),
                severity=severity,
            ))
    return issues


async def run_eslint(files: list[FileDiff]) -> ToolResult:
    """对 diff 中的 JS/TS 文件执行 ESLint 检查。"""
    js_files = [f for f in files if _is_js_file(f.filename)]
    if not js_files:
        return ToolResult(tool_name="eslint", success=True, raw_output="no js/ts files")

    all_issues: list[ToolIssue] = []
    raw_outputs: list[str] = []

    for file in js_files:
        if not file.patch:
            continue

        # 从 diff patch 中提取新增行内容写成临时文件
        new_lines = [
            line[1:]  # 去掉 "+" 前缀
            for line in file.patch.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ]
        if not new_lines:
            continue

        suffix = os.path.splitext(file.filename)[1] or ".js"
        with tempfile.NamedTemporaryFile(mode="w", suffix=suffix, delete=False) as tmp:
            tmp.write("\n".join(new_lines))
            tmp_path = tmp.name

        try:
            proc = await asyncio.create_subprocess_exec(
                "npx", "eslint", "--format", "json", "--no-eslintrc",
                "--rule", '{"no-console": "warn", "no-debugger": "error", "eqeqeq": "error"}',
                tmp_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
            raw = stdout.decode()
            raw_outputs.append(raw)
            all_issues.extend(_parse_eslint_output(raw, file.filename))
        except asyncio.TimeoutError:
            logger.warning("eslint timeout on %s", file.filename)
        except FileNotFoundError:
            # eslint 未安装，降级为 pattern 检查
            logger.warning("eslint not found, skipping")
            return ToolResult(tool_name="eslint", success=False, error="eslint not installed")
        finally:
            os.unlink(tmp_path)

    return ToolResult(
        tool_name="eslint",
        success=True,
        issues=all_issues,
        raw_output="\n".join(raw_outputs)[:2000],  # 截断避免 token 爆炸
    )
