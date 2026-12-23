import pytest
from sqlalchemy.pool import NullPool

from twiggy.db import Settings, create_database_engine
from twiggy.mcp_server import mcp_endpoint_url


def test_mcp_binding_uses_runtime_base_path(monkeypatch):
    monkeypatch.setenv("TWIGGY_MCP_SERVICE_URL", "https://binding.example/internal/service")
    assert mcp_endpoint_url() == "https://binding.example/internal/service/mcp"


def test_hosted_mcp_requires_binding(monkeypatch):
    monkeypatch.delenv("TWIGGY_MCP_SERVICE_URL", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    with pytest.raises(RuntimeError, match="MCP service binding"):
        mcp_endpoint_url()


def test_vercel_origin_keeps_preview_and_configured_alias(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.setenv("VERCEL_URL", "twiggy-preview.vercel.app")
    monkeypatch.setenv("VERCEL_BRANCH_URL", "twiggy-branch.vercel.app")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "twiggy.vercel.app")
    settings = Settings(_env_file=None, app_origin="https://example.com/")
    assert settings.browser_origins == [
        "https://example.com",
        "https://twiggy-branch.vercel.app",
        "https://twiggy-preview.vercel.app",
    ]


def test_supabase_transaction_pooler_uses_unprepared_connections(monkeypatch):
    settings = Settings(
        database_url="postgresql://postgres:test@aws-0-example.pooler.supabase.com:6543/postgres?sslmode=require"
    )
    engine = create_database_engine(settings.sqlalchemy_url)
    assert isinstance(engine.pool, NullPool)

    def connect(*args, **kwargs):
        assert kwargs["prepare_threshold"] is None
        assert kwargs["sslmode"] == "require"
        raise RuntimeError("connection intercepted")

    monkeypatch.setattr(engine.dialect.dbapi, "connect", connect)
    with pytest.raises(RuntimeError, match="connection intercepted"):
        engine.connect()
