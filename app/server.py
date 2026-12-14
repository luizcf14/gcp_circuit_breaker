"""Fábrica e configuração da aplicação FastAPI do GCP Circuit Breaker."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import dashboard_router, llm_router, ui_router
from app.core import STATIC_DIR
from app.scheduler import run_background_scheduler
from app.storage import init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    stop_event = asyncio.Event()
    scheduler_task = asyncio.create_task(run_background_scheduler(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        scheduler_task.cancel()


def create_app() -> FastAPI:
    application = FastAPI(
        title="GCP Circuit Breaker",
        version="2.0.0",
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def disable_static_cache(request: Request, call_next):
        response: Response = await call_next(request)
        if request.url.path in ("/", "/styles.css", "/app.js") or request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        return response

    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    application.include_router(ui_router)
    application.include_router(dashboard_router)
    application.include_router(llm_router)
    return application


app = create_app()
