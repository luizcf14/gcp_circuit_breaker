"""Cliente HTTP para o servidor Ollama local (healthcheck, fallback de tag Gemma 4 e parsing JSON)."""

from __future__ import annotations

import re
from typing import Any

import httpx


async def check_ollama_status(base_url: str, configured_model: str) -> dict[str, Any]:
    """Consulta o servidor Ollama local (/api/tags) para verificar disponibilidade e modelos instalados."""
    url = base_url.rstrip("/") + "/api/tags"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return {
                    "online": False,
                    "base_url": base_url,
                    "configured_model": configured_model,
                    "model_ready": False,
                    "installed_models": [],
                    "error": f"HTTP {resp.status_code}",
                }
            models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
            exact_or_prefix = any(
                m == configured_model or m.startswith(configured_model.split(":")[0])
                for m in models
            )
            return {
                "online": True,
                "base_url": base_url,
                "configured_model": configured_model,
                "model_ready": exact_or_prefix,
                "installed_models": models,
                "error": None,
            }
    except Exception as exc:
        return {
            "online": False,
            "base_url": base_url,
            "configured_model": configured_model,
            "model_ready": False,
            "installed_models": [],
            "error": str(exc),
        }


def resolve_effective_model(configured_model: str, installed_models: list[str], fallback_any: bool = False) -> str:
    if not installed_models or configured_model in installed_models:
        return configured_model
    gemma4_matches = [m for m in installed_models if "gemma4" in m.lower() or "gemma-4" in m.lower()]
    if gemma4_matches:
        return gemma4_matches[0]
    return installed_models[0] if fallback_any else configured_model


def extract_json_object(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text
