# 安全规范

## 敏感信息

- 禁止在代码中硬编码 API Key、Token、密码等敏感信息
- 所有密钥必须通过环境变量注入，使用 `import.meta.env.VITE_*` 读取
- 禁止将 `.env` 文件提交到 Git，必须有对应的 `.env.example`

## XSS 防护

- 禁止使用 `dangerouslySetInnerHTML`，如必须使用需经过 DOMPurify 净化
- 用户输入内容不得直接拼接到 HTML 字符串或 SQL 语句中
- 第三方内容展示必须做 CSP 限制

## 接口调用

- 所有 API 请求必须携带 CSRF Token（非 GET 请求）
- 敏感操作（删除、支付、权限变更）必须有二次确认
- 接口返回的用户数据必须在前端做字段白名单过滤，不允许直接展开 `...response.data`

## 依赖安全

- 禁止引入未经审核的第三方包
- 定期运行 `npm audit`，高危漏洞必须在下个迭代修复
- 锁定依赖版本（package-lock.json / pnpm-lock.yaml），禁止使用 `*` 或 `latest`
