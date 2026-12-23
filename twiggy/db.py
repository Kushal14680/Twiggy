import os
from datetime import UTC, datetime

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://twiggy:twiggy@127.0.0.1:5432/twiggy"
    app_origin: str | None = None
    mcp_url: str = "http://127.0.0.1:8000/mcp"
    cookie_secure: bool = True
    eval_enabled: bool = False
    eval_per_hour: int = 120
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-5-mini"
    deepgram_api_key: SecretStr = SecretStr("")
    cartesia_api_key: SecretStr = SecretStr("")
    cartesia_model: str = "sonic-3.5"
    cartesia_voice_id: str = "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc"

    @model_validator(mode="after")
    def render_settings(self):
        if os.getenv("RENDER") == "true":
            self.app_origin = os.environ["RENDER_EXTERNAL_URL"].rstrip("/")
            self.mcp_url = f"http://127.0.0.1:{os.environ.get('PORT', '10000')}/mcp"
        return self

    @property
    def vercel_hosted(self):
        return os.getenv("VERCEL") == "1" and os.getenv("VERCEL_ENV") in {"production", "preview"}

    @property
    def browser_origins(self):
        origins = {self.app_origin.rstrip("/")} if self.app_origin else set()
        if self.vercel_hosted:
            domains = ["VERCEL_URL", "VERCEL_BRANCH_URL"]
            if os.getenv("VERCEL_ENV") == "production":
                domains.append("VERCEL_PROJECT_PRODUCTION_URL")
            origins.update(f"https://{domain}" for key in domains if (domain := os.getenv(key)))
            return sorted(origins)
        return sorted(origins or {"http://localhost:5173"})

    @property
    def sqlalchemy_url(self):
        if self.database_url.startswith(("postgres://", "postgresql://")):
            return "postgresql+psycopg://" + self.database_url.split("://", 1)[1]
        return self.database_url


def create_database_engine(sqlalchemy_url):
    url = make_url(sqlalchemy_url)
    if url.port == 6543 and (url.host or "").endswith(".pooler.supabase.com"):
        # Supavisor handles pooling and its transaction mode cannot use prepared statements.
        return create_engine(url, poolclass=NullPool, connect_args={"prepare_threshold": None})
    return create_engine(url, pool_pre_ping=True)


settings = Settings()
engine = create_database_engine(settings.sqlalchemy_url)
Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def now():
    return datetime.now(UTC)
