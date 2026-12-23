from contextlib import asynccontextmanager

from fastapi import FastAPI

from .mcp_server import mcp, mcp_routes


@asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run():
        yield


app = FastAPI(
    title="Twiggy Commerce MCP",
    lifespan=lifespan,
    routes=mcp_routes(),
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
