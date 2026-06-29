"""将 ReviewReport 渲染为 GitHub PR 评论的 Markdown 格式。

置信度三级分层：
  >= 0.7  → 🔴 需修复（BLOCK，高置信，建议阻断合并）
  0.55–0.7 → 🟡 建议优化（SUGGEST 或低置信 BLOCK）
  < 0.55  → 🟡 建议优化 + 🔍 需人工复核（模型不确定，降级为建议并标记）
"""
from app.models import ReviewReport, Severity

_CONFIDENCE_BLOCK_THRESHOLD = 0.7   # BLOCK 生效的最低置信度
_CONFIDENCE_HUMAN_REVIEW = 0.55     # 低于此值附加人工复核标记


def format_comment(report: ReviewReport, skipped_files: list[str] | None = None) -> str:
    block_issues = [
        i for i in report.issues
        if i.severity == Severity.BLOCK and i.confidence >= _CONFIDENCE_BLOCK_THRESHOLD
    ]
    suggest_issues = [
        i for i in report.issues
        if i.severity == Severity.SUGGEST
        or (i.severity == Severity.BLOCK and i.confidence < _CONFIDENCE_BLOCK_THRESHOLD)
    ]

    lines: list[str] = []

    lines.append("## 🤖 PR Review Agent")
    lines.append("")
    lines.append(report.summary)
    lines.append("")

    # 工具调用情况
    if report.tools_called:
        lines.append(f"**检测工具：** {' · '.join(report.tools_called)}")
        lines.append("")

    # Block 问题（高置信，建议阻断合并）
    if block_issues:
        lines.append(f"### 🔴 需修复（{len(block_issues)} 项）")
        lines.append("")
        lines.append("以下问题置信度较高，建议在合并前修复：")
        lines.append("")
        for issue in block_issues:
            loc = f"`{issue.file}`" + (f" L{issue.line}" if issue.line else "")
            lines.append(f"- **[{issue.category}]** {loc}")
            lines.append(f"  {issue.message}")
            if issue.suggestion:
                lines.append(f"  > 💡 {issue.suggestion}")
        lines.append("")

    # Suggest 问题（含低置信降级的 BLOCK）
    if suggest_issues:
        lines.append(f"### 🟡 建议优化（{len(suggest_issues)} 项）")
        lines.append("")
        for issue in suggest_issues:
            loc = f"`{issue.file}`" + (f" L{issue.line}" if issue.line else "")
            # 三级分层：低于人工复核阈值时附加标记
            if issue.confidence < _CONFIDENCE_HUMAN_REVIEW:
                conf_note = f" _(置信度 {issue.confidence:.0%})_ 🔍 需人工复核"
            elif issue.confidence < 0.6:
                conf_note = f" _(置信度 {issue.confidence:.0%})_"
            else:
                conf_note = ""
            lines.append(f"- **[{issue.category}]** {loc}{conf_note}")
            lines.append(f"  {issue.message}")
            if issue.suggestion:
                lines.append(f"  > 💡 {issue.suggestion}")
        lines.append("")

    if not block_issues and not suggest_issues:
        lines.append("### ✅ 未发现明显问题")
        lines.append("")

    # 跳过文件提示
    if skipped_files:
        lines.append("### ⚠️ 部分文件未检测")
        lines.append("")
        lines.append(f"本次 PR 文件数量较多，以下 {len(skipped_files)} 个文件未纳入自动评审，请人工检查：")
        lines.append("")
        for f in skipped_files:
            lines.append(f"- `{f}`")
        lines.append("")

    lines.append("---")
    lines.append(f"_Commit: `{report.head_sha[:8]}`_")

    return "\n".join(lines)
