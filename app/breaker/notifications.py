"""Notificações externas via E-mail (SMTP/TLS) e Webhook para alertas, acionamentos e desacionamentos do disjuntor."""

from __future__ import annotations

import asyncio
import html
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Literal

import httpx

EventKind = Literal["ALERT", "BREAKER_TRIP", "BREAKER_UNTRIP", "TEST"]

UNTRIP_ACTIONS = {
    "ENABLE_API",
    "START_VM",
    "ENABLE_SERVICE_ACCOUNT",
    "UNLOCK_SNAPSHOT_GENERATION",
    "DISARM_MASTER_BREAKER",
}


def is_untrip_action(action: str) -> bool:
    """Retorna True quando a operação religa/libera (desaciona) um disjuntor."""
    return action.upper() in UNTRIP_ACTIONS


async def send_webhook_notification(webhook_url: str, payload: dict[str, Any]) -> None:
    if not webhook_url:
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            header_tag = payload.get("event_label") or f"GCP Circuit Breaker — {payload.get('severity', 'ALERT')}"
            text_msg = (
                f"⚡ *[{header_tag}]* "
                f"Projeto `{payload.get('project_id')}`\n"
                f"• *Evento:* {payload.get('title')}\n"
                f"• *Recurso:* `{payload.get('target')}`\n"
                f"• *Detalhe:* {payload.get('message')}\n"
                f"• *Status:* `{payload.get('breaker_status')}`"
            )
            await client.post(
                webhook_url,
                json={"text": text_msg, "content": text_msg, "event": payload},
            )
    except Exception:
        pass


def _build_email_message(
    settings: dict[str, Any], event_kind: EventKind, payload: dict[str, Any]
) -> EmailMessage:
    project_id = str(payload.get("project_id") or settings.get("project_id") or "gcp-project")
    severity = str(payload.get("severity") or "INFO").upper()
    title = str(payload.get("title") or "Evento de Segurança")
    target = str(payload.get("target") or "—")
    detail = str(payload.get("message") or "")
    status_line = str(payload.get("breaker_status") or "—")
    trigger_src = str(payload.get("trigger_source") or "GCP Circuit Breaker")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    if event_kind == "BREAKER_TRIP":
        badge_text = "DISJUNTOR ACIONADO (BLOQUEIO / OFF)"
        accent_hex = "#DC2626"
        subject = f"[DISJUNTOR ACIONADO] ({project_id}) {title} -> {target}"
    elif event_kind == "BREAKER_UNTRIP":
        badge_text = "DISJUNTOR DESACIONADO (RELIGADO / ON)"
        accent_hex = "#10B981"
        subject = f"[DISJUNTOR DESACIONADO] ({project_id}) {title} -> {target}"
    elif event_kind == "TEST":
        badge_text = "TESTE DE CONECTIVIDADE SMTP"
        accent_hex = "#2563EB"
        subject = f"[TESTE] GCP Circuit Breaker ({project_id}) — Canal de E-mail Ativo"
    else:
        badge_text = f"ALERTA ACIONADO ({severity})"
        accent_hex = "#D97706" if severity == "WARNING" else "#DC2626"
        subject = f"[ALERTA {severity}] ({project_id}) {title} — {target}"

    raw_from = str(settings.get("smtp_from") or "").strip()
    raw_user = str(settings.get("smtp_username") or "").strip()
    if raw_from:
        sender = raw_from
    elif "@" in raw_user:
        sender = f"GCP Circuit Breaker <{raw_user}>"
    else:
        sender = raw_user or "gcp-circuit-breaker@localhost"
    raw_recipients = settings.get("email_recipients") or []
    if isinstance(raw_recipients, str):
        recipients = [e.strip() for e in raw_recipients.split(",") if e.strip()]
    else:
        recipients = [str(e).strip() for e in raw_recipients if str(e).strip()]

    plain_body = (
        f"GCP CIRCUIT BREAKER — {badge_text}\n"
        f"============================================================\n"
        f"Projeto GCP : {project_id}\n"
        f"Evento      : {title}\n"
        f"Recurso     : {target}\n"
        f"Origem      : {trigger_src}\n"
        f"Horário     : {now_str}\n"
        f"------------------------------------------------------------\n"
        f"Detalhes:\n{detail}\n\n"
        f"Resposta do Disjuntor:\n{status_line}\n"
        f"============================================================\n"
        f"Painel Local: http://127.0.0.1:8787\n"
    )

    html_body = f"""<!DOCTYPE html>
<html lang="pt-BR">
<body style="margin:0;padding:24px;background-color:#0B0C10;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#F3F4F6;">
  <div style="max-width:640px;margin:0 auto;background-color:#14171F;border:1px solid #2A2F3D;border-radius:10px;overflow:hidden;">
    <div style="background-color:{accent_hex};padding:14px 20px;color:#FFFFFF;font-weight:700;font-size:13px;letter-spacing:0.05em;">
      GCP CIRCUIT BREAKER &bull; {html.escape(badge_text)}
    </div>
    <div style="padding:22px 24px;">
      <h2 style="margin:0 0 14px 0;font-size:18px;color:#FFFFFF;">{html.escape(title)}</h2>
      <table style="width:100%;border-collapse:collapse;font-size:13.5px;margin-bottom:16px;">
        <tr>
          <td style="padding:6px 0;color:#9CA3AF;width:140px;">Projeto GCP:</td>
          <td style="padding:6px 0;color:#FFFFFF;font-family:Consolas,monospace;font-weight:600;">{html.escape(project_id)}</td>
        </tr>
        <tr>
          <td style="padding:6px 0;color:#9CA3AF;">Recurso Alvo:</td>
          <td style="padding:6px 0;color:#FFFFFF;font-family:Consolas,monospace;">{html.escape(target)}</td>
        </tr>
        <tr>
          <td style="padding:6px 0;color:#9CA3AF;">Origem / Gatilho:</td>
          <td style="padding:6px 0;color:#D1D5DB;font-family:Consolas,monospace;">{html.escape(trigger_src)}</td>
        </tr>
        <tr>
          <td style="padding:6px 0;color:#9CA3AF;">Horário:</td>
          <td style="padding:6px 0;color:#D1D5DB;font-family:Consolas,monospace;">{html.escape(now_str)}</td>
        </tr>
      </table>
      <div style="background-color:#0B0C10;border:1px solid #2A2F3D;border-radius:8px;padding:14px 16px;margin-bottom:14px;">
        <div style="font-size:11px;text-transform:uppercase;color:#9CA3AF;margin-bottom:6px;font-weight:700;">Detalhamento</div>
        <div style="font-size:13.5px;color:#E5E7EB;line-height:1.55;">{html.escape(detail)}</div>
      </div>
      <div style="background-color:#0B0C10;border-left:3px solid {accent_hex};padding:10px 14px;font-family:Consolas,monospace;font-size:12.5px;color:#D1D5DB;">
        {html.escape(status_line)}
      </div>
    </div>
    <div style="padding:12px 24px;border-top:1px solid #2A2F3D;font-size:12px;color:#9CA3AF;">
      GCP Circuit Breaker &bull; Painel local: http://127.0.0.1:8787
    </div>
  </div>
</body>
</html>"""

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.set_content(plain_body)
    msg.add_alternative(html_body, subtype="html")
    return msg


def _extract_email_addr(raw: str) -> str:
    txt = raw.strip()
    if "<" in txt and ">" in txt:
        return txt.split("<", 1)[1].split(">", 1)[0].strip()
    return txt if "@" in txt else ""


def _send_smtp_sync(settings: dict[str, Any], msg: EmailMessage) -> tuple[bool, str]:
    host = str(settings.get("smtp_host") or "").strip()
    port = int(settings.get("smtp_port") or 587)
    use_tls = bool(settings.get("smtp_use_tls", True))
    username = str(settings.get("smtp_username") or "").strip()
    password = str(settings.get("smtp_password") or "")
    from_addr = _extract_email_addr(str(settings.get("smtp_from") or ""))

    if not username and from_addr and password:
        username = from_addr

    if not host:
        return False, "Servidor SMTP (smtp_host) não configurado."
    if not msg["To"]:
        return False, "Nenhum destinatário (email_recipients) configurado."

    is_local_relay = host in ("127.0.0.1", "localhost", "::1")
    if not is_local_relay and username and not password:
        return (
            False,
            f"Senha SMTP não informada para '{username}' (sem autenticação o servidor recusa relay externo com 554 Relay access denied). Digite a senha e clique em Salvar Parâmetros.",
        )
    if not is_local_relay and password and not username:
        return False, "Informe o campo 'Usuário SMTP' (e-mail completo da conta autenticada)."

    context = ssl.create_default_context()
    try:
        if port == 465 and use_tls:
            with smtplib.SMTP_SSL(host, port, timeout=15, context=context) as server:
                server.ehlo()
                if username and password:
                    server.login(username, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.ehlo()
                if use_tls:
                    server.starttls(context=context)
                    server.ehlo()
                if username and password:
                    server.login(username, password)
                server.send_message(msg)
        return True, f"E-mail enviado com sucesso para {msg['To']} via {host}:{port}."
    except Exception as exc:
        return False, f"Falha SMTP ({host}:{port}): {exc}"


async def send_email_notification(
    settings: dict[str, Any],
    event_kind: EventKind,
    payload: dict[str, Any],
    force: bool = False,
) -> tuple[bool, str]:
    """Envia notificação por e-mail de forma assíncrona caso o canal esteja habilitado para o tipo de evento."""
    if not force:
        if not settings.get("email_enabled", False):
            return False, "Notificações por e-mail desativadas."
        if event_kind == "ALERT" and not settings.get("email_on_alert", True):
            return False, "Envio para alertas desativado."
        if event_kind == "BREAKER_TRIP" and not settings.get("email_on_breaker_trip", True):
            return False, "Envio para acionamento de disjuntor desativado."
        if event_kind == "BREAKER_UNTRIP" and not settings.get("email_on_breaker_untrip", True):
            return False, "Envio para desacionamento de disjuntor desativado."

    msg = _build_email_message(settings, event_kind, payload)
    return await asyncio.to_thread(_send_smtp_sync, settings, msg)


async def notify_security_event(
    settings: dict[str, Any], event_kind: EventKind, payload: dict[str, Any]
) -> None:
    """Despacha em paralelo as notificações configuradas (E-mail SMTP + Webhook)."""
    tasks = [send_email_notification(settings, event_kind, payload)]
    webhook_url = str(settings.get("webhook_url") or "").strip()
    if webhook_url:
        tasks.append(send_webhook_notification(webhook_url, payload))
    await asyncio.gather(*tasks, return_exceptions=True)
