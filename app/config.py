from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite+aiosqlite:///db.sqlite3"
    MASTER_MNEMONIC: str = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"
    BLOCKCHAIN_PROVIDER_URL: str = "mock"
    CONFIRMATIONS_REQUIRED: int = 2

    MIN_SWEEP_AMOUNT_USDC: float = 1.0
    MIN_SWEEP_AMOUNT_ETH: float = 0.005

    JWT_SECRET_KEY: str = "change-me-in-production-use-a-long-random-secret"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()
