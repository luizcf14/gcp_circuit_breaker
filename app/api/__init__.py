"""Agregador de routers HTTP da aplicação."""

from .routes_dashboard import router as dashboard_router
from .routes_llm import router as llm_router
from .routes_ui import router as ui_router

__all__ = ["dashboard_router", "llm_router", "ui_router"]
