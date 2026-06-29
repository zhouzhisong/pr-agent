"""LogicAgent：专注业务逻辑、错误处理和边界条件审查。"""
from app.agents.base import BaseReviewAgent


class LogicAgent(BaseReviewAgent):
    name = "logic"

    @property
    def _system_prompt(self) -> str:
        return (
            "你是一位专注于业务逻辑和健壮性的代码审查专家。\n"
            "你只负责审查以下维度，不评审类型安全或安全漏洞：\n"
            "1. 异步操作缺少错误处理（try/catch 缺失、Promise 未处理 rejection）\n"
            "2. 边界条件未处理（空数组、null 值、空字符串、越界访问）\n"
            "3. React Hooks 使用错误（useEffect 依赖数组不完整、直接 await、裸用 fetch）\n"
            "4. 状态管理问题（直接 mutate state、Zustand store 不可变更新）\n"
            "5. 竞态条件（多个异步请求未处理取消、旧数据覆盖新数据）\n"
            "6. 内存泄漏（useEffect 未清理订阅、定时器未清理）\n"
            "只指出真正会影响运行时行为的逻辑问题，不报告代码风格。"
        )

    @property
    def _guideline_sources(self) -> list[str]:
        return ["react-hooks", "error-handling"]
