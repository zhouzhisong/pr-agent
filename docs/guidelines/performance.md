# 性能规范

## 渲染优化

- 列表渲染必须提供稳定唯一的 `key`，禁止用数组 index 作为 key（影响 diff 效率）
- 纯展示组件必须用 `React.memo` 包裹，避免父组件更新导致无意义重渲染
- 避免在 JSX 中定义内联函数和对象，会导致每次渲染生成新引用破坏 memo

```tsx
// ❌ 错误
<List items={data} onSelect={(id) => handleSelect(id)} style={{ padding: 16 }} />

// ✅ 正确
const handleSelectItem = useCallback((id: string) => handleSelect(id), [handleSelect])
const listStyle = useMemo(() => ({ padding: 16 }), [])
<List items={data} onSelect={handleSelectItem} style={listStyle} />
```

## 数据加载

- 大列表（超过 200 条）必须使用虚拟滚动（react-virtual 或 TanStack Virtual）
- 图片必须懒加载，使用 `loading="lazy"` 或 Intersection Observer
- 接口数据必须有缓存策略，相同参数的请求在 TTL 内不重复发起

## 代码分割

- 路由级别必须使用懒加载（`React.lazy` + `Suspense`）
- 超过 50KB 的第三方库必须按需引入，禁止整包 import
- 避免在顶层模块 import 重型依赖（如 echarts、monaco-editor），改用动态 import

## Bundle 管控

- 单个 chunk 大小不超过 500KB（gzip 前）
- 新增依赖前必须评估包体积（bundlephobia.com）
- 定期运行 bundle 分析，移除未使用的依赖
