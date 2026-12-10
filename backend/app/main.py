# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""FastAPI application entry point.

Run: ``python -m app.main`` (from backend/) or via scripts/start.sh / systemd.
"""
from __future__ import annotations

import logging
import signal
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import api, public
from app.config import PROJECT_ROOT, Settings, get_settings
from app.database.session import init_engine, run_migrations
from app.market_data.angel_ws import AngelWebSocketStream
from app.market_data.angelone import AngelOneProvider
from app.scheduler.jobs import JobRunner
from app.services.context import AppContext, build_context
from app.services.settings_service import record_error, record_event
from app.services.trading_service import TradingService
from app.utils.logging_setup import configure_logging

log = logging.getLogger(__name__)
DASHBOARD_DIR = PROJECT_ROOT / "frontend" / "dashboard"


def bootstrap(settings: Settings, ctx: AppContext | None = None) -> tuple[AppContext, TradingService, JobRunner]:
    run_migrations(settings.db_path)
    init_engine(settings.db_path)
    ctx = ctx or build_context(settings)
    svc = TradingService(ctx)
    runner = JobRunner(ctx, svc)
    return ctx, svc, runner


def _maybe_stream(ctx: AppContext) -> None:
    if not ctx.settings.angel_websocket_enabled:
        return
    angel = next((p for p in ctx.md.providers if isinstance(p, AngelOneProvider) and p.is_configured()), None)
    if angel:
        ctx.md.stream = AngelWebSocketStream(ctx.settings.angel_ws_url, ctx.settings.angel_api_key,
                                             ctx.settings.angel_client_code, angel)


def create_app(settings: Settings | None = None, ctx: AppContext | None = None, start_scheduler: bool = True) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(settings.log_dir, settings.log_level, settings.secret_values())
        c, svc, runner = bootstrap(settings, ctx)
        app.state.ctx, app.state.svc, app.state.runner = c, svc, runner
        try:
            if start_scheduler:
                # Crash recovery runs synchronously; slow checks (network, instrument
                # download) and catch-up run in a background thread so the API is up at once.
                runner.mark_interrupted()
                _maybe_stream(c)
                runner.start(run_startup=True)
            else:
                runner.startup()
        except Exception as exc:
            record_error("startup", exc)
            c.notifier.send("app_failure", f"startup error: {type(exc).__name__}")
        yield
        log.info("shutting down")
        runner.shutdown()
        c.md.close()

    app = FastAPI(title="Indian Stock AI Agent (paper trading)", version="1.0.0", lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.include_router(public)
    app.include_router(api)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):  # noqa: ANN202
        record_error(f"api:{request.url.path}", exc)
        return JSONResponse({"detail": f"internal error: {type(exc).__name__}"}, status_code=500)

    @app.middleware("http")
    async def _security_headers(request: Request, call_next):  # noqa: ANN202
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'")
        return resp

    if DASHBOARD_DIR.exists():
        app.mount("/static", StaticFiles(directory=DASHBOARD_DIR), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(DASHBOARD_DIR / "index.html")

    return app


def main() -> None:
    import uvicorn

    settings = get_settings()
    if settings.host not in ("127.0.0.1", "localhost", "::1") and not settings.dashboard_token:
        raise SystemExit("Refusing to bind to a non-localhost address without DASHBOARD_TOKEN set.")
    config = uvicorn.Config(create_app(settings), host=settings.host, port=settings.port, log_config=None,
                            timeout_graceful_shutdown=20)
    server = uvicorn.Server(config)
    # SIGTERM from systemd -> uvicorn graceful shutdown -> lifespan cleanup.
    signal.signal(signal.SIGTERM, lambda *_: setattr(server, "should_exit", True))
    server.run()


if __name__ == "__main__":
    main()
