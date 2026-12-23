import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.routing import Route

from . import commerce
from .api import api, check_origin
from .db import Session
from .genie_api import router as genie_router
from .mcp_server import BearerMCP, mcp
from .voice import router as voice_router

logger = logging.getLogger(__name__)
BUILD = Path(__file__).resolve().parents[1] / "web" / "dist"
mcp_endpoint = BearerMCP()


async def maintain():
    cycle = 0
    while True:
        try:
            await asyncio.to_thread(commerce.sweep_orders)
            if cycle % 30 == 0:
                await asyncio.to_thread(commerce.sweep_expired)
        except Exception:
            logger.exception("Twiggy maintenance failed")
        cycle += 1
        await asyncio.sleep(2)


@asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run():
        maintenance = asyncio.create_task(maintain())
        try:
            yield
        finally:
            maintenance.cancel()
            await asyncio.gather(maintenance, return_exceptions=True)


app = FastAPI(title="Twiggy", lifespan=lifespan)
app.include_router(api)
app.include_router(genie_router)
app.include_router(voice_router)


@app.middleware("http")
async def browser_origin(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.method not in {"GET", "HEAD", "OPTIONS"}:
        from fastapi import HTTPException

        try:
            check_origin(request)
        except HTTPException as error:
            return JSONResponse({"detail": error.detail}, status_code=error.status_code)
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


@app.exception_handler(commerce.CommerceError)
async def commerce_error(_, error):
    return JSONResponse({"error": error.code, "detail": str(error)}, status_code=error.status)


@app.get("/healthz", include_in_schema=False)
def health():
    with Session() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ok"}


# ASGI route keeps the public endpoint at /mcp, with no mandatory slash redirect.
app.router.routes.append(Route("/mcp", mcp_endpoint))
app.router.routes.append(Route("/mcp/", mcp_endpoint))

if (BUILD / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=BUILD / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def frontend():
    return (
        FileResponse(BUILD / "index.html")
        if (BUILD / "index.html").is_file()
        else JSONResponse(
            {
                "status": "api_ready",
                "frontend": "Start Vite or build the frontend to serve it here.",
            }
        )
    )
