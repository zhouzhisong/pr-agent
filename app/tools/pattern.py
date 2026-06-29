"""Pattern 检测工具：正则扫描常见前端反模式，不依赖外部命令。"""
import re

from app.models import FileDiff, Severity, ToolIssue, ToolResult

# skip_pattern：整行匹配时跳过该规则（用于排除误报场景）
_NAMED_CONST_ASSIGN = re.compile(r'^\s*(export\s+)?(const|let|var)\s+[A-Z_][A-Z0-9_]*\s*=\s*\d+')

# 每条规则：(rule_id, severity, pattern, message, suggestion, skip_pattern | None)
_RULES: list[tuple[str, Severity, re.Pattern, str, str, re.Pattern | None]] = [
    (
        "no-hardcode-url",
        Severity.BLOCK,
        re.compile(r'["\']https?://(?!localhost)[^"\']{10,}["\']'),
        "疑似 hardcode 外部 URL，生产/测试环境可能指向不同地址",
        "使用环境变量或配置文件管理 URL",
        None,
    ),
    (
        "no-console-log",
        Severity.SUGGEST,
        re.compile(r'\bconsole\.(log|debug|info)\s*\('),
        "console.log 未清理",
        "生产代码移除 console 语句，或替换为统一日志工具",
        None,
    ),
    (
        "no-todo-fixme",
        Severity.SUGGEST,
        re.compile(r'\b(TODO|FIXME|HACK|XXX)\b'),
        "代码中存在 TODO/FIXME 标记",
        "在合并前处理或转为 issue 跟踪",
        None,
    ),
    (
        "missing-error-handling",
        Severity.BLOCK,
        re.compile(r'await\s+\w+\([^)]*\)(?!\s*\.\s*catch)(?![^;]*try)'),
        "await 表达式可能缺少错误处理",
        "添加 try/catch 或 .catch() 处理异步异常",
        None,
    ),
    (
        "no-magic-number",
        Severity.SUGGEST,
        re.compile(r'(?<!["\'\w])\b(?!0\b|1\b)\d{2,}\b(?!["\'\w])'),
        "疑似 magic number，可读性差",
        "提取为具名常量（const MAX_RETRY = 3）",
        _NAMED_CONST_ASSIGN,  # 跳过 const MAX = 100 这类具名常量赋值
    ),
    (
        "no-any-type",
        Severity.SUGGEST,
        re.compile(r':\s*any\b'),
        "TypeScript 使用了 any 类型",
        "替换为具体类型或 unknown，保持类型安全",
        None,
    ),
    (
        "img-missing-alt",
        Severity.BLOCK,
        re.compile(r'<img(?![^>]*\balt\s*=)[^>]*>'),
        "<img> 标签缺少 alt 属性，影响无障碍访问",
        '添加 alt 描述，装饰性图片使用 alt=""',
        None,
    ),
    (
        "button-missing-type",
        Severity.SUGGEST,
        re.compile(r'<button(?![^>]*\btype\s*=)[^>]*>'),
        "<button> 未指定 type 属性，默认 submit 可能意外提交表单",
        '明确指定 type="button" 或 type="submit"',
        None,
    ),
]


def _extract_line_number(patch: str, match_pos: int) -> int | None:
    """根据 match 在 patch 字符串中的位置，反推大致行号。"""
    lines_before = patch[:match_pos].splitlines()
    current_line = 1
    for line in lines_before:
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            if m:
                current_line = int(m.group(1))
        elif line.startswith("+"):
            current_line += 1
    return current_line


async def run_pattern_check(files: list[FileDiff]) -> ToolResult:
    issues: list[ToolIssue] = []

    for file in files:
        if not file.patch:
            continue

        # 只检查新增行（以 "+" 开头）
        added_lines = [
            (i, line[1:])
            for i, line in enumerate(file.patch.splitlines())
            if line.startswith("+") and not line.startswith("+++")
        ]

        for _, line_content in added_lines:
            for rule_id, severity, pattern, message, suggestion, skip_pattern in _RULES:
                # skip_pattern 匹配时说明是允许的写法，跳过
                if skip_pattern and skip_pattern.search(line_content):
                    continue
                if pattern.search(line_content):
                    issues.append(ToolIssue(
                        file=file.filename,
                        line=None,
                        rule=rule_id,
                        message=message,
                        severity=severity,
                    ))
                    break  # 每行每规则只报一次

    return ToolResult(
        tool_name="pattern",
        success=True,
        issues=issues,
    )
