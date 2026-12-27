import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit

import structlog
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import api, approvals, boards, login_api, mcp_api, notices, notify_api, orgs, status
from app.config import get_settings
from app.db import Db, engine, sessionmaker
from app.lamp import Lamp
from app.notify import Notifier

WEB = Path(__file__).resolve().parent.parent / "web" / "dist"

# What a browser needs to show push messages, or to install the board on a phone's home screen.
ROOT_FILES = {
    "sw.js": "text/javascript",
    "manifest.webmanifest": "application/manifest+json",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(settings.log_level.upper())),
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
    )
    app.state.lamp = Lamp(settings.lamp_ip, sessionmaker(), settings.session_stale_minutes, settings.timezone)
    app.state.notifier = Notifier(settings, sessionmaker())
    watchers = [
        asyncio.create_task(app.state.lamp.watch()),
        asyncio.create_task(app.state.notifier.watch()),
    ]
    async with mcp_api.running(app):
        yield
    for watcher in watchers:
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher
    await engine().dispose()


app = FastAPI(title="projectboard", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    # Another website must not be able to act with your login (CSRF). SameSite=Strict already stops
    # that in browsers; other apps on the same domain count as "same site", so check the origin too.
    origin = request.headers.get("origin")
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and origin
        and urlsplit(origin).netloc != request.headers.get("host")
    ):
        return JSONResponse({"detail": "This request came from another site"}, 403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if get_settings().cookie_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/healthz")
async def healthz(db: Db) -> dict[str, str]:
    await db.execute(text("SELECT 1"))
    return {"status": "ok"}


app.include_router(login_api.router, prefix="/api")
app.include_router(api.router, prefix="/api")
app.include_router(boards.router, prefix="/api")
app.include_router(orgs.router, prefix="/api")
app.include_router(approvals.router, prefix="/api")
app.include_router(status.router, prefix="/api")
app.include_router(notices.router, prefix="/api")
app.include_router(notify_api.router, prefix="/api")
app.include_router(mcp_api.router, prefix="/api")

if WEB.is_dir():
    app.mount("/assets", StaticFiles(directory=WEB / "assets"))

    @app.get("/{path:path}")
    async def page(path: str) -> Response:
        """The web app handles its own addresses, so every page address gets index.html."""
        if path.startswith(("api/", ".well-known/")):  # Claude looks there for a kind of login we don't have
            raise HTTPException(404, "Not found")
        if path in ROOT_FILES:
            return FileResponse(
                WEB / path, media_type=ROOT_FILES[path], headers={"Cache-Control": "no-cache"}
            )
        no_cache = {"Cache-Control": "no-cache"}
        if status_page := re.fullmatch(f"status/({status.ADDRESS})", path):
            # On a phone's home screen this page is an app of its own, which starts here.
            html = (WEB / "index.html").read_text(encoding="utf-8")
            own = f"/api/status/{status_page[1]}/manifest"
            return HTMLResponse(html.replace("/manifest.webmanifest", own), headers=no_cache)
        return FileResponse(WEB / "index.html", headers=no_cache)
