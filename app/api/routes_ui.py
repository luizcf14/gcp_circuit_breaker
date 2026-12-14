"""Rotas de interface estática (HTML, CSS, JS e favicon)."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse, Response

from app.core import STATIC_DIR

router = APIRouter(tags=["ui"])


@router.get("/")
async def index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@router.get("/styles.css")
async def root_styles() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "styles.css"), media_type="text/css")


@router.get("/app.js")
async def root_app_js() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "app.js"), media_type="application/javascript")


@router.get("/favicon.ico")
async def root_favicon() -> Response:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="7" fill="#101013" stroke="#32323B"/>'
        '<circle cx="16" cy="16" r="5" fill="#10B981"/>'
        "</svg>"
    )
    return Response(content=svg, media_type="image/svg+xml")
