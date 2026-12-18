from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_WORK_DIR = Path(__file__).resolve().parent.parent.parent


def fallback_sqlite() -> str:
    DEFAULT_DATA_DIR = DEFAULT_WORK_DIR / "data"
    DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)
    sqlite_path = (DEFAULT_DATA_DIR / "digest.db").as_posix()
    return f"sqlite+aiosqlite:///{sqlite_path}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=DEFAULT_WORK_DIR / ".env",
        extra="ignore",
    )

    DATABASE_URL: str = Field(default_factory=fallback_sqlite)
    SHARE_BASE_URL: str = "http://127.0.0.1:8070"
    
    SIGNING_SECRET: str = "dev-insecure-secret-change-me"
    UNLOCK_TICKET_TTL_SECONDS: int = 1800

    UNLOCK_RATE_LIMIT_MAX: int = 5
    UNLOCK_RATE_LIMIT_WINDOW_SECONDS: int = 60
    REDIS_URL: str | None = None


settings = Settings()

if __name__ == "__main__":
    print(settings.DATABASE_URL)