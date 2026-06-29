"""
本地验证脚本：模拟完整 RAG → LLM 评审链路
不需要启动服务，不需要 GitHub webhook
直接看 LLM 是否引用了团队规范给出评审意见
"""
import asyncio
import sys
from pathlib import Path

# 确保项目根目录在 Python 路径中
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.models import DiffCategory, FileDiff, PREventPayload
from app.rag.retriever import retrieve_guidelines
from app.llm.reviewer import build_review_prompt, call_llm_review

# ---------- 模拟一个包含多个问题的 PR ----------
# 问题清单：
# 1. useEffect 里裸用 fetch（违反 react-hooks 规范）
# 2. catch(e: any)（违反 typescript 规范）
# 3. console.log 遗留（pattern 规则）
# 4. img 缺少 alt（accessibility 规则）

MOCK_PATCH = """\
+import React from 'react'
+
+export function UserProfile({ userId }) {
+  const [user, setUser] = React.useState(null)
+  const [error, setError] = React.useState(null)
+
+  React.useEffect(() => {
+    async function load() {
+      try {
+        const resp = await fetch('/api/users/' + userId)
+        const data = await resp.json()
+        setUser(data)
+        console.log('user loaded', data)
+      } catch (e: any) {
+        setError(e.message)
+      }
+    }
+    load()
+  }, [userId])
+
+  if (!user) return null
+
+  return (
+    <div>
+      <img src={user.avatar} />
+      <h2>{user.name}</h2>
+      <p>{user.bio}</p>
+    </div>
+  )
+}
"""

MOCK_FILES = [
    FileDiff(
        filename="src/components/UserProfile.tsx",
        status="added",
        additions=32,
        deletions=0,
        patch=MOCK_PATCH,
        category=DiffCategory.UI_COMPONENT,
    )
]

MOCK_PR = PREventPayload(
    repo_full_name="zhouzhisong/ai-react-app",
    pr_number=99,
    pr_title="feat: add UserProfile component",
    head_sha="abc1234567890",
    base_sha="def456",
    pr_url="https://github.com/zhouzhisong/ai-react-app/pull/99",
)


async def main():
    print("=" * 60)
    print("PR Review Agent — 本地验证")
    print("=" * 60)

    # Step 1: RAG 检索
    print("\n[1/3] RAG 检索团队规范...")
    guidelines = retrieve_guidelines(MOCK_FILES)
    if guidelines:
        print(f"  ✅ 检索到 {len(guidelines)} 条相关规范:")
        for g in guidelines:
            print(f"     [{g['source']}] distance={g['distance']} | {g['text'][:70].strip()}...")
    else:
        print("  ⚠️  未检索到规范（RAG 索引可能为空，先运行 build_index）")

    # Step 2: 构建 Prompt
    print("\n[2/3] 构建 Review Prompt...")
    prompt = build_review_prompt(
        pr_event=MOCK_PR,
        diff_files=MOCK_FILES,
        tool_results={},
        guidelines=guidelines,
    )
    has_guidelines = "团队规范" in prompt
    print(f"  prompt 长度: {len(prompt)} 字符")
    print(f"  包含团队规范: {'✅ 是' if has_guidelines else '❌ 否'}")

    # Step 3: 调用 LLM
    print("\n[3/3] 调用 LLM 评审（需要 Ollama 运行中）...")
    report = await call_llm_review(
        prompt=prompt,
        pr_number=MOCK_PR.pr_number,
        repo_full_name=MOCK_PR.repo_full_name,
        head_sha=MOCK_PR.head_sha,
    )

    # 输出结果
    print("\n" + "=" * 60)
    print("评审结果")
    print("=" * 60)
    print(f"\n📝 整体评价:\n{report.summary}")
    print(f"\n📊 Token 消耗: {report.token_usage}")

    if not report.issues:
        print("\n✅ LLM 未发现问题")
    else:
        print(f"\n🔍 发现 {len(report.issues)} 个问题:")
        for i, issue in enumerate(report.issues, 1):
            loc = f"{issue.file}" + (f":{issue.line}" if issue.line else "")
            print(f"\n  [{i}] {issue.severity.value.upper()} | {issue.category} | 置信度 {issue.confidence:.0%}")
            print(f"      文件: {loc}")
            print(f"      问题: {issue.message}")
            print(f"      建议: {issue.suggestion}")

    # 检查是否引用了团队规范
    print("\n" + "=" * 60)
    print("规范命中检查")
    print("=" * 60)
    guideline_keywords = ["useRequest", "unknown", "ErrorBoundary", "React.memo", "useCallback"]
    for kw in guideline_keywords:
        hits = [i for i in report.issues if kw in i.message or kw in i.suggestion]
        if hits:
            print(f"  ✅ '{kw}' 被引用（{len(hits)} 条意见）")
        else:
            print(f"  ➖ '{kw}' 未被引用")


if __name__ == "__main__":
    asyncio.run(main())
