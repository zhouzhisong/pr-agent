# TypeScript 规范

## 类型安全

- 禁止使用 `any`，替代方案：`unknown`（需要类型收窄）、`never`（不可能到达的分支）
- 函数参数和返回值必须显式标注类型，禁止依赖类型推断省略返回值类型
- 禁止使用类型断言 `as` 绕过类型检查，如必须使用需加注释说明原因

```ts
// ❌ 错误
function process(data: any) { ... }
const value = response as SomeType

// ✅ 正确
function process(data: unknown) {
  if (typeof data === 'string') { ... }
}
```

## 接口定义

- API 请求和响应必须有完整的 TypeScript 接口定义，放在 `src/types/` 目录
- 接口命名：请求用 `XxxRequest`，响应用 `XxxResponse`，业务模型用 `XxxModel`
- 禁止用 `Object` 或 `{}` 作为类型，必须明确字段结构

## Null 安全

- 开启 `strictNullChecks`，所有可能为 null/undefined 的值必须显式处理
- 使用可选链 `?.` 和空值合并 `??` 代替手动判断
- 禁止使用非空断言 `!`，除非能100%确保不为空并加注释

## 枚举

- 状态值、类型标识使用 `const enum` 或字符串字面量联合类型，禁止魔法字符串
- 枚举值必须有注释说明含义
