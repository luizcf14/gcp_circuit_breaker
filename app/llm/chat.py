"""Chat conversacional em streaming (NDJSON) com o Gemma 4 local sobre os Cloud Audit Logs e avaliações."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

from app.storage import (
    append_llm_chat_message,
    list_alerts,
    list_llm_audits,
    list_llm_chat_messages,
)

from .ollama_client import check_ollama_status, resolve_effective_model
from .schemas import build_chat_system_prompt


def _build_chat_messages_and_model(
    user_message: str,
    posture: dict[str, Any] | None,
    settings: dict[str, Any],
    installed: list[str],
) -> tuple[str, list[dict[str, str]]]:
    configured_model = str(settings.get("llm_model", "gemma4:24b"))
    effective_model = resolve_effective_model(configured_model, installed, fallback_any=True)

    latest_audits = list_llm_audits(limit=1)
    latest_eval = latest_audits[0] if latest_audits else None
    open_alerts = [
        {
            "id": a["id"],
            "severity": a["severity"],
            "rule": a["rule_name"],
            "target": a["target_resource"],
            "msg": a["message"],
        }
        for a in list_alerts(limit=15)
        if not a["acknowledged"]
    ]

    grounding_ctx: dict[str, Any] = {
        "project_id": settings["project_id"],
        "breaker_mode": settings.get("breaker_mode", "DRY_RUN"),
        "latest_gemma_evaluation": (
            {
                "audited_at": latest_eval["audited_at"],
                "model": latest_eval["model"],
                "status": latest_eval["status"],
                "risk_score": latest_eval["risk_score"],
                "summary": latest_eval["summary"],
                "findings": latest_eval["findings"],
            }
            if latest_eval
            else None
        ),
        "open_alerts": open_alerts,
    }

    if posture:
        entries = posture.get("registry", {}).get("audit_entries", [])
        grounding_ctx["summary"] = posture.get("summary", {})
        grounding_ctx["recent_audit_logs"] = [
            {
                "ts": e.get("timestamp", ""),
                "principal": e.get("principal", ""),
                "svc": e.get("service", ""),
                "method": e.get("method", ""),
                "res": str(e.get("resource", ""))[-64:],
                "ip": e.get("caller_ip", ""),
            }
            for e in entries[:22]
        ]
        grounding_ctx["top_apis_15m"] = [
            {
                "svc": a["service"],
                "on": a["enabled"],
                "r15m": a["requests_15m"],
                "e4xx": a["errors_4xx_15m"],
                "r24h": a["requests_24h"],
            }
            for a in posture.get("apis", {}).get("apis", [])[:10]
        ]
        grounding_ctx["artifact_registry"] = [
            {
                "repo": f"{r['location']}/{r['name']}",
                "imgs": [img["uri"].split("/")[-1][:45] for img in r.get("recent_images", [])[:2]],
            }
            for r in posture.get("registry", {}).get("repositories", [])[:6]
        ]

    prior_history = list_llm_chat_messages(limit=6)
    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": build_chat_system_prompt(settings)
            + "\n\nCONTEXTO ATUAL DO PROJETO E LOGS:\n"
            + json.dumps(grounding_ctx, ensure_ascii=False, separators=(",", ":")),
        }
    ]
    for msg in prior_history:
        if msg["role"] in ("user", "assistant"):
            messages.append({"role": msg["role"], "content": msg["content"]})
    messages.append({"role": "user", "content": user_message})
    return effective_model, messages


async def stream_chat_with_llm_about_logs(
    user_message: str, posture: dict[str, Any] | None, settings: dict[str, Any]
) -> AsyncIterator[str]:
    """Streaming token a token (NDJSON) do Gemma 4 local fundamentado nos Cloud Audit Logs e na avaliação."""
    base_url = str(settings.get("ollama_base_url", "http://127.0.0.1:11434")).rstrip("/")
    configured_model = str(settings.get("llm_model", "gemma4:24b"))
    ollama_info = await check_ollama_status(base_url, configured_model)
    if not ollama_info["online"]:
        yield json.dumps({"error": f"Ollama offline em {base_url}. Inicie 'ollama serve'."}, ensure_ascii=False) + "\n"
        return

    effective_model, messages = _build_chat_messages_and_model(
        user_message, posture, settings, ollama_info["installed_models"]
    )
    append_llm_chat_message("user", user_message, model=effective_model)

    full_reply: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=240.0) as client:
            async with client.stream(
                "POST",
                f"{base_url}/api/chat",
                json={
                    "model": effective_model,
                    "messages": messages,
                    "think": False,
                    "stream": True,
                    "options": {"temperature": 0.2},
                },
            ) as resp:
                if resp.status_code != 200:
                    err_body = (await resp.aread()).decode("utf-8", errors="replace")[:260]
                    yield json.dumps({"error": f"Ollama HTTP {resp.status_code}: {err_body}"}, ensure_ascii=False) + "\n"
                    return
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    delta = chunk.get("message", {}).get("content", "")
                    if delta:
                        full_reply.append(delta)
                        yield json.dumps(
                            {"delta": delta, "model": effective_model, "done": False},
                            ensure_ascii=False,
                        ) + "\n"
                    if chunk.get("done"):
                        break
    except Exception as exc:
        yield json.dumps({"error": str(exc)}, ensure_ascii=False) + "\n"
        return

    final_text = "".join(full_reply).strip()
    append_llm_chat_message("assistant", final_text, model=effective_model)
    yield json.dumps(
        {
            "delta": "",
            "model": effective_model,
            "done": True,
            "messages": list_llm_chat_messages(limit=40),
        },
        ensure_ascii=False,
    ) + "\n"


async def chat_with_llm_about_logs(
    user_message: str, posture: dict[str, Any] | None, settings: dict[str, Any]
) -> dict[str, Any]:
    """Fallback síncrono do chat com Gemma 4."""
    base_url = str(settings.get("ollama_base_url", "http://127.0.0.1:11434")).rstrip("/")
    configured_model = str(settings.get("llm_model", "gemma4:24b"))
    ollama_info = await check_ollama_status(base_url, configured_model)
    if not ollama_info["online"]:
        raise RuntimeError(f"Ollama local offline em {base_url}. Inicie 'ollama serve'.")

    effective_model, messages = _build_chat_messages_and_model(
        user_message, posture, settings, ollama_info["installed_models"]
    )
    append_llm_chat_message("user", user_message, model=effective_model)

    async with httpx.AsyncClient(timeout=240.0) as client:
        resp = await client.post(
            f"{base_url}/api/chat",
            json={
                "model": effective_model,
                "messages": messages,
                "think": False,
                "stream": False,
                "options": {"temperature": 0.2},
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:280]}")
        reply_text = resp.json().get("message", {}).get("content", "").strip()

    append_llm_chat_message("assistant", reply_text, model=effective_model)
    return {
        "model": effective_model,
        "reply": reply_text,
        "messages": list_llm_chat_messages(limit=40),
    }
