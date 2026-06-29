"""SecurityAgent：专注安全问题审查。"""
from app.agents.base import BaseReviewAgent
from app.models import DiffCategory, FileDiff


class SecurityAgent(BaseReviewAgent):
    name = "security"

    @property
    def _system_prompt(self) -> str:
        return (
            "你是一位专注于前端安全的代码审查专家。\n"
            "你只负责审查以下安全维度，不评审其他内容：\n"
            "1. 硬编码敏感信息（API Key、Token、密码、生产环境 URL）\n"
            "2. XSS 风险（dangerouslySetInnerHTML、未经净化的用户输入）\n"
            "3. 依赖注入和原型链污染\n"
            "4. 不安全的数据传输（明文 HTTP、敏感数据暴露）\n"
            "5. 权限控制缺失（缺少鉴权检查、越权访问）\n"
            "只指出真实的安全风险，不报告代码风格或性能问题。"
        )

    @property
    def _guideline_sources(self) -> list[str]:
        return ["security"]

    def _should_run(self, files: list[FileDiff]) -> bool:
        # 纯样式文件不需要安全审查
        return any(f.category != DiffCategory.STYLE for f in files)
