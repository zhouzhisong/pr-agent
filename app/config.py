from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # GitHub
    github_token: str = ""           # Personal Access Token，用于拉 diff、写 PR 评论
    github_webhook_secret: str = ""  # Webhook 签名密钥，用于验证请求确实来自 GitHub

    # LLM
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"

    # Redis（存储 Workflow 中间状态）
    redis_url: str = "redis://localhost:6379/0"

    # 服务自身
    log_level: str = "INFO"


settings = Settings()
