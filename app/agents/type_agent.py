"""TypeAgent：专注 TypeScript 类型安全审查。"""
from app.agents.base import BaseReviewAgent
from app.models import DiffCategory, FileDiff


class TypeAgent(BaseReviewAgent):
    name = "typescript"

    @property
    def _system_prompt(self) -> str:
        return (
            "你是一位专注于 TypeScript 类型安全的代码审查专家。\n"
            "你只负责审查以下类型安全维度，不评审其他内容：\n"
            "1. any 类型滥用（catch 块、函数参数、返回值）\n"
            "2. 类型断言 as 绕过类型检查\n"
            "3. 非空断言 ! 的不安全使用\n"
            "4. 缺少函数返回值类型标注\n"
            "5. null/undefined 未处理导致的潜在运行时错误\n"
            "6. 接口定义不完整或使用 Object/{} 作为类型\n"
            "重要：catch(e: unknown) 是 TypeScript 官方推荐写法，不要指出为问题。\n"
            "只指出真实的类型安全问题，不报告代码风格或业务逻辑问题。"
        )

    @property
    def _guideline_sources(self) -> list[str]:
        return ["typescript"]

    def _should_run(self, files: list[FileDiff]) -> bool:
        # 只审查 TypeScript 文件
        ts_exts = (".ts", ".tsx")
        return any(f.filename.endswith(ts_exts) for f in files)
