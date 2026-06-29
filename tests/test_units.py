"""
单元测试：用 pytest + respx 拦截 HTTP 请求，测试各模块逻辑。
不需要启动服务，不需要 Redis，不需要真实 GitHub。

安装测试依赖：
  pip3 install pytest pytest-asyncio respx

运行：
  cd /Users/liuruowen/Desktop/pr-agent
  python3 -m pytest tests/test_units.py -v
"""
import json

import pytest
import respx
from httpx import Response

from app.github.client import fetch_pr_files
from app.models import DiffCategory, FileDiff, Severity
from app.tools.complexity import run_complexity_check
from app.tools.pattern import run_pattern_check
from app.workflow.comment_formatter import format_comment
from app.models import ReviewIssue, ReviewReport


# ---------- GitHub client ----------

@pytest.mark.asyncio
@respx.mock
async def test_fetch_pr_files_categorizes_correctly():
    """fetch_pr_files 应该正确识别文件类型。"""
    mock_response = [
        {
            "filename": "src/components/UserProfile.tsx",
            "status": "modified",
            "additions": 30,
            "deletions": 5,
            "patch": "@@ -1,5 +1,8 @@\n+import React from 'react';\n+console.log('debug');\n+const url = 'https://api.example.com/users';\n",
        },
        {
            "filename": "src/utils/format.ts",
            "status": "added",
            "additions": 15,
            "deletions": 0,
            "patch": "@@ -0,0 +1,15 @@\n+export function formatDate(d: any) {\n+  return d.toISOString();\n+}\n",
        },
        {
            "filename": "src/styles/main.scss",
            "status": "modified",
            "additions": 5,
            "deletions": 2,
            "patch": "@@ -1,3 +1,6 @@\n+.container { color: red; }\n",
        },
    ]

    respx.get("https://api.github.com/repos/owner/repo/pulls/1/files").mock(
        return_value=Response(200, json=mock_response)
    )

    files = await fetch_pr_files("owner/repo", 1)

    assert len(files) == 3
    assert files[0].category == DiffCategory.UI_COMPONENT
    assert files[1].category == DiffCategory.UTILITY
    assert files[2].category == DiffCategory.STYLE


# ---------- Pattern tool ----------

@pytest.mark.asyncio
async def test_pattern_detects_console_log():
    files = [FileDiff(
        filename="src/app.ts",
        status="modified",
        additions=3,
        deletions=0,
        patch="@@ -1,1 +1,3 @@\n+const x = 1;\n+console.log('test');\n+const y = 2;\n",
    )]
    result = await run_pattern_check(files)
    assert result.success
    rules = [i.rule for i in result.issues]
    assert "no-console-log" in rules


@pytest.mark.asyncio
async def test_pattern_detects_hardcode_url():
    files = [FileDiff(
        filename="src/api.ts",
        status="added",
        additions=2,
        deletions=0,
        patch="@@ -0,0 +1,2 @@\n+const BASE = 'https://api.production.com/v1';\n+export default BASE;\n",
    )]
    result = await run_pattern_check(files)
    rules = [i.rule for i in result.issues]
    assert "no-hardcode-url" in rules


@pytest.mark.asyncio
async def test_pattern_detects_img_missing_alt():
    files = [FileDiff(
        filename="src/components/Avatar.tsx",
        status="added",
        additions=1,
        deletions=0,
        patch="@@ -0,0 +1 @@\n+<img src={user.avatar} className=\"avatar\" />\n",
    )]
    result = await run_pattern_check(files)
    rules = [i.rule for i in result.issues]
    assert "img-missing-alt" in rules


@pytest.mark.asyncio
async def test_pattern_clean_file_has_no_issues():
    files = [FileDiff(
        filename="src/utils/math.ts",
        status="added",
        additions=3,
        deletions=0,
        patch="@@ -0,0 +1,3 @@\n+export const add = (a: number, b: number) => a + b;\n+export const MAX = 100;\n",
    )]
    result = await run_pattern_check(files)
    assert result.success
    assert len(result.issues) == 0


# ---------- Complexity tool ----------

@pytest.mark.asyncio
async def test_complexity_detects_large_file():
    files = [FileDiff(
        filename="src/monster.ts",
        status="added",
        additions=350,
        deletions=0,
        patch="@@ -0,0 +1,1 @@\n+// big file\n",
    )]
    result = await run_complexity_check(files)
    rules = [i.rule for i in result.issues]
    assert "max-file-additions" in rules


@pytest.mark.asyncio
async def test_complexity_detects_deep_nesting():
    deep_patch = "@@ -0,0 +1,10 @@\n"
    deep_patch += "+if (a) {\n+  if (b) {\n+    if (c) {\n+      if (d) {\n+        if (e) {\n"
    deep_patch += "+        }\n+      }\n+    }\n+  }\n+}\n"

    files = [FileDiff(
        filename="src/logic.ts",
        status="modified",
        additions=10,
        deletions=0,
        patch=deep_patch,
    )]
    result = await run_complexity_check(files)
    rules = [i.rule for i in result.issues]
    assert "max-depth" in rules


# ---------- Comment formatter ----------

def test_comment_formatter_block_above_threshold():
    """高置信度 Block 问题应该出现在 🔴 需修复区域。"""
    report = ReviewReport(
        pr_number=1,
        repo_full_name="owner/repo",
        head_sha="abc1234",
        summary="发现若干问题，建议修复后合并。",
        issues=[
            ReviewIssue(
                file="src/app.tsx",
                line=10,
                severity=Severity.BLOCK,
                confidence=0.9,
                category="accessibility",
                message="img 缺少 alt 属性",
                suggestion='添加 alt=""',
            ),
            ReviewIssue(
                file="src/utils.ts",
                line=None,
                severity=Severity.SUGGEST,
                confidence=0.5,
                category="style",
                message="建议提取常量",
                suggestion="使用具名常量",
            ),
        ],
    )
    comment = format_comment(report)

    assert "🔴 需修复" in comment
    assert "🟡 建议优化" in comment
    assert "img 缺少 alt 属性" in comment
    assert "abc1234" in comment


def test_comment_formatter_low_confidence_block_goes_to_suggest():
    """低置信度 Block 问题应该降级到 🟡 建议区域，不阻断合并。"""
    report = ReviewReport(
        pr_number=2,
        repo_full_name="owner/repo",
        head_sha="def5678",
        summary="整体质量不错。",
        issues=[
            ReviewIssue(
                file="src/comp.tsx",
                line=5,
                severity=Severity.BLOCK,
                confidence=0.4,  # 低置信度
                category="error-handling",
                message="可能缺少错误处理",
                suggestion="添加 try/catch",
            ),
        ],
    )
    comment = format_comment(report)

    assert "🔴 需修复" not in comment
    assert "🟡 建议优化" in comment


def test_comment_formatter_all_pass():
    """没有问题时显示 ✅。"""
    report = ReviewReport(
        pr_number=3,
        repo_full_name="owner/repo",
        head_sha="ghi9999",
        summary="代码质量良好。",
        issues=[],
    )
    comment = format_comment(report)
    assert "✅" in comment
