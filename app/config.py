# app/config.py
from pydantic import AnyUrl
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: AnyUrl = "postgresql+asyncpg://postgres:postgres@localhost:5432/migrator"

    class Config:
        env_file = ".env"


settings = Settings()
