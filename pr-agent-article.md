# 我用 Python 做了一个 AI 代码审查 Agent，全自动接入 GitHub CI/CD

> PR 提交后自动触发 → 六阶段 Workflow → Multi-agent 并行审查 → 结构化意见回写 GitHub，全程无需人工介入。

---

## 为什么要做这个

做过团队 Code Review 的人都知道这些痛点：

- 提了 PR 要等半天才有人看
- 每个人 Review 标准不一样，同一个问题今天 pass 明天 block
- 机械性的检查（类型错误、安全漏洞、规范违反）占用了大量 Review 时间
- 大 PR 没人愿意仔细看

CI 里跑 ESLint 只能发现规则性错误，发现不了"这个 useEffect 缺了依赖项会导致闭包问题"或者"这里直接传 any 绕过了类型系统"这类需要理解代码意图的问题。

于是我做了这个：**GitHub Webhook 触发，多阶段 AI 分析，结构化结果回写 PR 评论**。

---

## 整体架构

```
GitHub PR 提交
      │
      ▼
  Webhook 推送
      │  (立即返回 202，异步处理)
      ▼
┌─────────────────────────────────────────────┐
│              六阶段 Workflow                  │
│                                             │
│  Stage 1  fetch_diff    拉取 PR diff         │
│      ↓                                      │
│  Stage 2  run_tools     静态工具扫描          │
│      ↓                                      │
│  Stage 3  RAG 检索      动态拉取团队规范       │
│      ↓                                      │
│  Stage 4  Multi-agent   三专项 Agent 并行     │
│      ↓    ┌──────────────────────────┐      │
│           │ LogicAgent               │      │
│           │ SecurityAgent  (并发)    │      │
│           │ TypeAgent                │      │
│           └──────────────────────────┘      │
│      ↓                                      │
│  Stage 5  LLM 汇总      去重 + 置信度分层    │
│      ↓                                      │
│  Stage 6  post_comment  回写 GitHub 评论     │
└─────────────────────────────────────────────┘
      │
      ▼  每个阶段完成后持久化到 Redis（支持断点重跑）
```

技术栈：Python FastAPI · ChromaDB · Redis · asyncio · OpenAI-compatible API（本地 Ollama 或云端模型）

---

## 关键设计决策

### 1. 为什么立即返回 202，异步执行

GitHub Webhook 的超时是 10 秒。一次完整的 AI Review 需要几十秒到几分钟（取决于模型）。如果同步处理，GitHub 会认为超时失败并重试，导致重复触发。

```python
@app.post("/webhook/github")
async def github_webhook(request: Request, background_tasks: BackgroundTasks, ...):
    # ... 验证签名、解析 payload
    background_tasks.add_task(run_workflow, state)
    return {"status": "accepted", "run_id": run_id}  # 立即返回 202
```

`BackgroundTasks` 是 FastAPI 内置的异步任务机制，`add_task` 调用后立即返回，任务在后台 asyncio 事件循环里跑。

### 2. 六阶段串行 + Redis 断点重跑

每个阶段结束后把整个 `WorkflowState` 序列化进 Redis：

```python
class WorkflowState(BaseModel):
    diff_files: list[FileDiff] = []
    tool_results: dict[str, ToolResult] = {}
    guidelines: list[dict] = []
    agent_issues: list[ReviewIssue] = []
    report: ReviewReport | None = None
    stages_done: dict[str, bool] = {
        "fetch_diff": False,
        "run_tools": False,
        "retrieve_guidelines": False,
        "run_agents": False,
        "llm_review": False,
        "post_comment": False,
    }
```

每个 Stage 入口第一行判断：

```python
async def _stage_fetch_diff(state: WorkflowState) -> WorkflowState:
    if state.stages_done.get("fetch_diff"):
        return state  # 已完成，直接跳过
    # ... 执行逻辑
    return await mark_stage_done(state, "fetch_diff")
```

假设 Stage 5（LLM 汇总）因为网络超时失败了，重跑时 Stage 1-4 全部跳过，从 Stage 5 重新开始。不重复调用 LLM，不浪费 token。

### 3. 为什么拆成三个专项 Agent

早期版本用一个 Agent 做所有检查，发现两个问题：

1. **Prompt 太长**，模型注意力分散，同时关注类型安全、安全漏洞、业务逻辑三个维度，每个都做得不够好
2. **互相干扰**，TypeAgent 发现了类型问题，SecurityAgent 又发现了同一处，合并困难

拆成三个专项 Agent 后：

```python
_AGENTS = [LogicAgent(), SecurityAgent(), TypeAgent()]

async def run_agents(files, tool_results):
    tasks = [agent.run(files, tool_results) for agent in _AGENTS]
    results = await asyncio.gather(*tasks, return_exceptions=True)
```

`asyncio.gather` 同时启动三个协程，等待网络 IO 时互相不阻塞。`return_exceptions=True` 保证单个 Agent 失败不影响其他 Agent。

每个 Agent 职责单一，system prompt 聚焦：

- **LogicAgent**：async 错误、边界条件、Hooks 误用、竞态条件
- **SecurityAgent**：硬编码密钥、XSS、不安全的数据传输
- **TypeAgent**：只跑 `.ts/.tsx` 文件，关注类型安全

---

## RAG：接入团队自己的规范文档

通用 LLM 不知道你们团队的规范。比如团队约定"catch 参数必须用 `unknown` 而不是 `any`"，LLM 不知道这个约定就可能视而不见。

解决方案：把团队规范写成 Markdown 文档，入库向量数据库，审查时按文件类型动态检索相关规范注入 context。

```
docs/guidelines/
├── typescript.md      # TypeScript 规范
├── react-hooks.md     # React Hooks 规范
├── error-handling.md  # 异常处理规范
├── security.md        # 安全规范
└── performance.md     # 性能规范
```

检索逻辑：

```python
_CATEGORY_SOURCES = {
    DiffCategory.UI_COMPONENT: ["react-hooks", "performance"],
    DiffCategory.BUSINESS_LOGIC: ["error-handling", "react-hooks"],
    DiffCategory.UTILITY: ["error-handling", "typescript"],
}

def retrieve_guidelines(files: list[FileDiff]) -> list[dict]:
    # 根据文件类型确定检索范围
    sources = set()
    for f in files:
        sources.update(_CATEGORY_SOURCES.get(f.category, []))
    # 向量检索，过滤距离 > 0.5 的不相关结果
    return [r for r in retrieve(query, sources) if r["distance"] <= 0.5]
```

实测效果：PR 里有 `useEffect` 相关代码，RAG 能召回 `react-hooks.md` 里的相关规范片段，距离约 0.29，远低于阈值。

---

## 工程健壮性细节

### Secret 遮蔽：diff 进 LLM 前的安全防线

这是容易被忽视但企业必须有的一层。代码里可能有硬编码的 API Key、Token，不加处理就发给云端 LLM，会泄漏到模型日志里。

```python
_RULES = [
    (re.compile(r'\bsk-[A-Za-z0-9\-_]{20,}'), "***OPENAI_KEY***"),
    (re.compile(r'\b(?:ghp|gho|ghs)_[A-Za-z0-9_]{20,}'), "***GH_TOKEN***"),
    (re.compile(r'\bAKIA[0-9A-Z]{16}\b'), "***AWS_KEY_ID***"),
    # ... 共7条规则
]

def sanitize_files(files: list[FileDiff]) -> tuple[list[FileDiff], int]:
    # Stage 1 结束、进入任何 LLM 调用之前调用
```

### 置信度三级分层

LLM 给出的意见置信度参差不齐，全部 block 会烦死开发者，全部 suggest 又没有约束力。

```
confidence >= 0.7  →  🔴 需修复（建议阻断合并）
confidence 0.55-0.7 → 🟡 建议优化
confidence < 0.55   → 🟡 建议优化 + 🔍 需人工复核
```

### 根据 PR 意图减少误报

早期版本对重构 PR 会提"这里命名不规范"，对 bug fix PR 会说"你这个改法不如换另一种"，都是废话。

加了意图识别：

```python
def _infer_pr_intent(title: str) -> str:
    if any(k in title.lower() for k in ("fix", "bug", "修复")):
        return "这是一个 bug 修复 PR，重点关注修复逻辑是否正确，不要对修复方式本身提出风格建议。"
    if any(k in title.lower() for k in ("refactor", "重构")):
        return "这是一个重构 PR，作者在主动改善代码质量，不要重复指出已经被修复的问题。"
    # ...
```

这段描述注入 prompt，让 LLM 知道这次 PR 的上下文。

### GitHub API 指数退避重试

```python
_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}

async def _request_with_retry(method, url, **kwargs):
    for attempt in range(3):
        resp = await client.request(method, url, **kwargs)
        if resp.status_code not in _RETRYABLE_STATUSES:
            return resp
        wait = 2 ** attempt  # 1s → 2s → 4s
        await asyncio.sleep(wait)
```

### 评论 upsert，同一 PR 多次 push 不堆叠

在评论里埋一个隐藏标记：

```python
_BOT_MARKER = "<!-- pr-agent-review -->"

async def upsert_pr_comment(repo, pr_number, body):
    existing = await find_bot_comment(repo, pr_number)
    if existing:
        await update_comment(existing["id"], body)  # 更新
    else:
        await create_comment(repo, pr_number, body)  # 新建
```

---

## 效果量化：Eval 框架

不能靠感觉说"效果不错"，要有数据。

做了一套评测框架，对每个测试用例计算 Precision / Recall / F1：

```
用例         期望  发现  命中  误报     P      R     F1   BlockR
case_001       3     4     3     1   75%   100%   86%   100%
case_002       2     2     2     0  100%   100%  100%   100%
case_clean     0     0     0     0  100%   100%  100%    N/A
─────────────────────────────────────────────────────────────
合计           5     6     5     1   83%   100%   91%

📊 核心指标:
   整体 Recall         : 100%
   Block 级 Recall     : 100%  ← 最关键（漏 block 比漏 suggest 危害大 10×）
   误报率（无问题用例）  : 0 条/用例
```

**Block 级 Recall 比整体 Recall 更重要**：漏掉一个安全漏洞比漏掉一个代码风格问题严重得多，要单独跟踪。

---

## 真实效果展示

对这个 PR 触发审查（`fix: replace any with unknown in error handler`）：

```markdown
## 🤖 PR Review Agent

本次 PR 成功地将错误处理中的 `any` 类型替换为更安全的 `unknown` 类型，
符合团队规范。新增的代码逻辑也正确实现了异常捕获和上报机制。
唯一可以优化的是在构造新的 Error 对象时，如何最大程度地保留原始错误的信息结构。

### 🟡 建议优化（2 项）

- **[any 类型滥用]** `src/lib/llm/stream.ts`
  在调用 `onError?.(error instanceof Error ? error : new Error(String(error)))` 时，
  如果 `error` 是非标准对象，转换为 `Error` 对象可能丢失原始堆栈信息。
  > 💡 考虑将 `onError` 的签名调整为接受 `unknown` 类型，让接收方自行判断和处理。
```

LLM 理解了这次 PR 的意图（是在把 `any` 改成 `unknown`），没有反过来质疑这个方向，而是在这个方向上指出了更深的问题：转换方式可以更优雅。这是 ESLint 发现不了的。

---

## 踩坑记录

**坑1：chromadb 是同步库，直接 await 会阻塞事件循环**

```python
# ❌ 错误：chromadb 调用会阻塞整个 asyncio 事件循环
guidelines = await retrieve_guidelines(files)

# ✅ 正确：扔进线程池
guidelines = await asyncio.get_event_loop().run_in_executor(
    None, retrieve_guidelines, files
)
```

**坑2：小模型的 Function Calling 经常返回空**

用 qwen2.5:3b 时，Function Calling 的 `tool_calls` 字段经常是 `None`，整个 Stage 5 就废了。两个解决方案：
1. 换更大的模型（gemma4:e4b 稳定多了）
2. 做 JSON mode fallback，Function Calling 失败时降级

**坑3：LLM 容易对已经修复的问题反向建议**

比如 PR 是把 `any` 改成 `unknown`，LLM 可能反而说"这里用 unknown 不如用 any 简单"。解决方案是在 system prompt 里明确：

```
TypeScript 严格模式下的最佳实践（unknown > any）是正确的，不要质疑
```

**坑4：Agent 之间会发现重复的问题**

LogicAgent 和 TypeAgent 都可能发现同一处类型问题。用三元组 `(file, line, category)` 去重，保留置信度更高的那条。

---

## 性能与扩展性

**当前瓶颈**：LLM 推理速度，不是服务器

- 本地 Ollama（gemma4:e4b）：~200秒/次
- 云端 GPT-4o：~15-20秒/次
- 云端 DeepSeek-V3：~10-15秒/次，成本更低

**并发能力估算**（以GPT-4o Tier 2 为例）：

```
每次 PR Review 消耗约 9,400 tokens
GPT-4o 速率限制：450,000 tokens/分钟
理论最大并发：~47 个 PR Review/分钟
```

20 人小团队完全够用。

**水平扩展方案**：换真实 Redis + Celery 任务队列，多个 uvicorn worker 各自处理 Workflow，LLM 调用之间互不阻塞。

---

## 总结

这个项目解决了一个真实的工程问题：**把 AI 代码审查从"Demo 效果"变成"可以放进团队 CI/CD 的工具"**。

核心工程价值：

| 特性 | 解决的问题 |
|---|---|
| 六阶段串行 + Redis 持久化 | LLM 调用失败后不从头重跑 |
| Multi-agent 并行 | 专项审查质量高于通用大 prompt |
| RAG 规范检索 | 审查结果符合团队约定，不只是通用建议 |
| 置信度三级分层 | 减少噪音，高置信才阻断合并 |
| Secret 遮蔽 | 企业数据安全的基本要求 |
| PR 意图识别 | 显著降低误报率 |

**下一步想做的**：接入 GitHub Status Check，让 bot 的 Block 结论能真正锁住 Merge 按钮，而不只是一条评论。

---

> 项目地址：[GitHub](https://github.com/zhouzhisong/pr-agent)
> 
> 如果对某个模块的实现细节感兴趣，欢迎评论区交流。
