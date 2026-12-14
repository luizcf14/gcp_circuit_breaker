"""Fachada pública do subsistema de IA local (Gemma 4 via Ollama)."""

from .auditor import run_llm_registry_and_log_audit
from .chat import chat_with_llm_about_logs, stream_chat_with_llm_about_logs
from .ollama_client import check_ollama_status

__all__ = [
    "chat_with_llm_about_logs",
    "check_ollama_status",
    "run_llm_registry_and_log_audit",
    "stream_chat_with_llm_about_logs",
]
