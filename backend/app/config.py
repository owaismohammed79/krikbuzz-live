from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/krikbuzz"
    REDIS_URL: str = "redis://localhost:6379/0"
    JWT_SECRET: str = "dev-super-secret-change-in-prod"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 1440
    ADMIN_EMAIL: str = "admin@krikbuzz.live"
    ADMIN_PASSWORD: str = "admin123456"
    GEMINI_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    SIMULATOR_INTERVAL_SEC: float = 2.0
    RUN_EMBEDDED_SIMULATOR: bool = False


settings = Settings()
