from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_WORK_DIR = Path(__file__).resolve().parent.parent.parent


def build_default_sqlite_url() -> str:
    default_data_dir = DEFAULT_WORK_DIR / "data"
    default_data_dir.mkdir(parents=True, exist_ok=True)
    sqlite_path = (default_data_dir / "digest.db").as_posix()
    return f"sqlite+aiosqlite:///{sqlite_path}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=DEFAULT_WORK_DIR / ".env",
        extra="ignore",
    )

    DATABASE_URL: str = Field(default_factory=build_default_sqlite_url)
    SHARE_BASE_URL: str = "http://127.0.0.1:8070"
    
    SIGNING_SECRET: str = "dev-insecure-secret-change-me"
    UNLOCK_TICKET_TTL_SECONDS: int = 1800

    UNLOCK_RATE_LIMIT_MAX: int = 5
    UNLOCK_RATE_LIMIT_WINDOW_SECONDS: int = 60
    REDIS_URL: str | None = None

    # v0.3 AI 结构化抽取配置（默认对齐 DeepSeek 官方 OpenAI 兼容接口）
    LLM_API_KEY: str | None = None
    LLM_BASE_URL: str = "https://api.deepseek.com/v1"
    LLM_MODEL: str = "deepseek-chat"
    LLM_TIMEOUT_SECONDS: float = 30.0
    LLM_MAX_RETRIES: int = 2
    LLM_DISABLE_THINKING: bool = False


settings = Settings()

if __name__ == "__main__":
    print(settings.DATABASE_URL)