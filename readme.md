 完整版数据流：

  GitHub Webhook（PR元数据）↓ Stage 1
  GitHub API 拉diff → FileDiff[]，secret遮蔽
      ↓ Stage 2
  ESLint/complexity扫描 →ToolResult{}
      ↓ Stage 3
  ChromaDB 按文件类型检索规范 → guidelines[]
      ↓ Stage 4
  三个 Agent 并发跑 → agent_issues[]（去重）
      ↓ Stage 5
  LLM 汇总（FC/JSON降级）→ 合并 agent_issues + llm_issues → ReviewReport
      ↓ Stage 6
  格式化 Markdown → upsert 到 GitHub PR评论

  每个 Stage 结束存一次Redis，中间任何一步挂掉重跑时从断点继续。