"""CaveMan Drop application factory."""

from __future__ import annotations

import asyncio
import html
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import storage
from .config import settings
from .i18n import lang_for, t
from .negotiation import wants_html
from .routes import docs, pages, preview, private_api, public_api, system
from .routes import og as og_routes
from .ui import page


async def _tmp_sweeper() -> None:
    while True:
        await asyncio.sleep(3600)
        storage.sweep_tmp()


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage.sweep_tmp()
    task = asyncio.create_task(_tmp_sweeper())
    try:
        yield
    finally:
        task.cancel()


async def _timing(request: Request, call_next):
    request.state.t0 = time.time()
    return await call_next(request)


class _NoCacheStaticFiles(StaticFiles):
    """Static files revalidate on every use (cheap 304 via etag).

    Starlette sends no Cache-Control, so browsers apply heuristic
    freshness based on Last-Modified age — an app.js untouched for weeks
    looks fresh for weeks, and phones kept running stale upload code
    after deploys (the iOS "still crashes/hashes whole file" reports).
    no-cache forces revalidation while keeping etag 304s cheap; the
    ?v=<mtime> URLs from ui._static_v handle the instant-bust case.
    """

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


def create_app() -> FastAPI:
    app = FastAPI(title="CaveMan Drop", version="2.0.0", docs_url="/swagger", redoc_url=None, lifespan=lifespan)
    app.middleware("http")(_timing)
    app.add_middleware(SessionMiddleware, secret_key=settings.secret_key)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    static_dir = os.path.join(os.path.dirname(__file__), "static")
    app.mount("/static", _NoCacheStaticFiles(directory=static_dir), name="static")

    app.include_router(og_routes.router)
    app.include_router(preview.router)
    app.include_router(pages.router)
    app.include_router(public_api.router)
    app.include_router(private_api.router)
    app.include_router(system.router)
    app.include_router(docs.router)

    # Root-level short links last: /<code>.<ext> is a valid download URL but
    # every dotted literal (/llms.txt, …) must keep its exact-route
    # precedence. Non-hex stems (favicon.ico, robots.txt) 404 in the resolver.
    # The /p variants preview inline (same as ?preview=1) and give caches a
    # distinct URL from the attachment download, e.g. /55acc8.mp4/p.
    async def _short_preview(request: Request, code: str, ext: str = ""):
        return await public_api.short_link(request, code, ext, True)

    app.get("/{code}.{ext}/p")(_short_preview)
    app.head("/{code}.{ext}/p")(_short_preview)
    app.get("/{code}/p")(_short_preview)
    app.head("/{code}/p")(_short_preview)
    app.get("/{code}.{ext}")(public_api.short_link)
    app.head("/{code}.{ext}")(public_api.short_link)

    async def _short_no_ext(request: Request, code: str, preview: bool = False):
        return await public_api.short_link(request, code, "", preview)

    app.get("/{code}")(_short_no_ext)
    app.head("/{code}")(_short_no_ext)

    @app.exception_handler(404)
    async def not_found(request: Request, _exc: Exception):
        if wants_html(request):
            lang = lang_for(request)
            return HTMLResponse(
                page(
                    t(lang, "not_found"),
                    '<mdui-card variant="outlined" class="card-pad">'
                    f"<h1>404</h1><p>{html.escape(t(lang, 'not_found_any'))}</p>"
                    f'<a href="/"><mdui-button>{html.escape(t(lang, "nav_home"))}</mdui-button></a></mdui-card>',
                    lang=lang,
                ),
                status_code=404,
            )
        return JSONResponse(status_code=404, content={"error": "not found"})

    return app


app = create_app()
