# 错误处理规范

## 异步操作

- 所有 async/await 调用必须有 try/catch，禁止裸写 await 不处理异常
- catch 块禁止空实现（`catch (e) {}`），至少要上报错误或给用户提示
- TypeScript 中 catch 参数类型必须为 `unknown`，不允许 `any`

```ts
// ❌ 错误
try {
  await saveData()
} catch (e: any) {
  console.log(e.message)
}

// ✅ 正确
try {
  await saveData()
} catch (error: unknown) {
  const msg = error instanceof Error ? error.message : '未知错误'
  toast.error(msg)
  logger.error('saveData failed', error)
}
```

## API 错误分级

- `4xx` 错误（业务异常）：Toast 提示用户，不上报监控
- `5xx` 错误（服务异常）：Toast 提示 + 上报监控 + 记录 request_id
- 网络超时：提示重试，不上报监控

## 边界处理

- 列表组件必须处理 empty state，渲染空状态占位而非空白区域
- 图片必须有 `alt` 属性，加载失败时显示占位图
- 用户输入必须做长度和格式校验，不允许直接传给后端

## 全局兜底

- 顶层必须有 ErrorBoundary，防止局部错误白屏整个应用
- ErrorBoundary 捕获后必须上报错误监控（Sentry 或内部 SDK）
