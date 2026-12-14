"""Notificações externas via Webhook (Slack, Google Chat, Discord ou JSON genérico)."""

from __future__ import annotations

from typing import Any

import httpx


async def send_webhook_notification(webhook_url: str, payload: dict[str, Any]) -> None:
    if not webhook_url:
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            text_msg = (
                f"⚡ *[GCP Circuit Breaker — {payload.get('severity', 'ALERT')}]* "
                f"Projeto `{payload.get('project_id')}`\n"
                f"• *Regra:* {payload.get('title')}\n"
                f"• *Recurso:* `{payload.get('target')}`\n"
                f"• *Detalhe:* {payload.get('message')}\n"
                f"• *Ação do Disjuntor:* `{payload.get('breaker_status')}`"
            )
            await client.post(
                webhook_url,
                json={"text": text_msg, "content": text_msg, "event": payload},
            )
    except Exception:
        pass
