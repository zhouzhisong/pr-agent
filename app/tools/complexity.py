"""复杂度检测工具：扫描 diff 中的函数长度、嵌套深度等指标。"""
import re

from app.models import FileDiff, Severity, ToolIssue, ToolResult

_MAX_FUNCTION_LINES = 60
_MAX_NESTING_DEPTH = 4
_MAX_FILE_ADDITIONS = 300  # 单次 PR 单文件新增行数上限


def _count_nesting_depth(lines: list[str]) -> int:
    """粗略统计最大花括号嵌套深度。"""
    depth = 0
    max_depth = 0
    for line in lines:
        depth += line.count("{") - line.count("}")
        depth = max(0, depth)
        max_depth = max(max_depth, depth)
    return max_depth


def _find_long_functions(lines: list[str], filename: str) -> list[ToolIssue]:
    """检测函数体行数超过阈值的情况。"""
    issues = []
    func_pattern = re.compile(
        r"^\+\s*(async\s+)?function\s+\w+|"
        r"^\+\s*(const|let)\s+\w+\s*=\s*(async\s*)?\(|"
        r"^\+\s*\w+\s*\([^)]*\)\s*\{"
    )
    func_start_line = None
    func_line_count = 0
    line_no = 0

    for raw_line in lines:
        if raw_line.startswith("@@"):
            # 解析 diff hunk header 获取起始行号
            m = re.search(r"\+(\d+)", raw_line)
            if m:
                line_no = int(m.group(1)) - 1
            func_start_line = None
            func_line_count = 0
            continue

        line_no += 1
        if not raw_line.startswith("+"):
            continue

        content = raw_line[1:]
        if func_pattern.match(raw_line):
            func_start_line = line_no
            func_line_count = 0
        elif func_start_line is not None:
            func_line_count += 1
            if content.strip() == "}" and func_line_count > _MAX_FUNCTION_LINES:
                issues.append(ToolIssue(
                    file=filename,
                    line=func_start_line,
                    rule="max-lines-per-function",
                    message=f"函数体约 {func_line_count} 行，超过建议上限 {_MAX_FUNCTION_LINES} 行",
                    severity=Severity.SUGGEST,
                ))
                func_start_line = None

    return issues


async def run_complexity_check(files: list[FileDiff]) -> ToolResult:
    issues: list[ToolIssue] = []

    for file in files:
        if not file.patch:
            continue

        lines = file.patch.splitlines()
        new_lines = [l[1:] for l in lines if l.startswith("+") and not l.startswith("+++")]

        # 检测文件新增行数是否过大
        if file.additions > _MAX_FILE_ADDITIONS:
            issues.append(ToolIssue(
                file=file.filename,
                line=None,
                rule="max-file-additions",
                message=f"单次 PR 新增 {file.additions} 行，建议拆分成多个小 PR",
                severity=Severity.SUGGEST,
            ))

        # 检测嵌套深度
        depth = _count_nesting_depth(new_lines)
        if depth > _MAX_NESTING_DEPTH:
            issues.append(ToolIssue(
                file=file.filename,
                line=None,
                rule="max-depth",
                message=f"代码嵌套深度约 {depth} 层，超过建议上限 {_MAX_NESTING_DEPTH} 层",
                severity=Severity.SUGGEST,
            ))

        issues.extend(_find_long_functions(lines, file.filename))

    return ToolResult(
        tool_name="complexity",
        success=True,
        issues=issues,
    )
