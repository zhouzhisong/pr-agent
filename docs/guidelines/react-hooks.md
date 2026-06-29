# React Hooks 规范

## 异步请求

- 所有异步数据请求必须使用 `useRequest` hook，禁止在组件内裸用 `fetch` 或 `axios`
- `useRequest` 统一处理 loading / error / data 三态，避免各自维护状态
- 禁止在 `useEffect` 内直接 `await`，必须定义内部 async 函数再调用

```tsx
// ❌ 错误
useEffect(() => {
  const data = await fetchUser(id)
  setUser(data)
}, [id])

// ✅ 正确
const { data: user, loading } = useRequest(() => fetchUser(id), { refreshDeps: [id] })
```

## 依赖数组

- `useEffect` / `useCallback` / `useMemo` 必须填写完整依赖数组，禁止使用空数组规避更新
- 如果某个值确实不需要触发重新执行，用 `useRef` 保存而非省略依赖

## 自定义 Hook

- 涉及业务逻辑的 Hook 必须放在 `src/hooks/` 目录下，不允许在组件文件内定义复杂 Hook
- Hook 文件命名格式：`use<Domain><Action>.ts`，如 `useUserProfile.ts`
- 自定义 Hook 必须有单元测试

## 状态管理

- 跨组件共享状态使用 Zustand，禁止用 Context 传递频繁变化的数据（会导致全树重渲染）
- Zustand store 更新必须使用不可变模式（spread / immer），禁止直接 mutate state
