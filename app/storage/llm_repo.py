"""Repositório de auditorias estruturadas e histórico de chat do Gemma 4 (Ollama)."""

from __future__ import annotations

import json
from typing import Any

from .connection import DB_LOCK, get_connection, utc_now_iso


def save_llm_audit(
    *,
    model: str,
    risk_score: int,
    status: str,
    summary: str,
    findings: list[dict[str, Any]],
    raw_context_stats: dict[str, Any],
) -> int:
    now = utc_now_iso()
    with DB_LOCK, get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO llm_audits
            (audited_at, model, risk_score, status, summary, findings_json, raw_context_stats_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                model,
                risk_score,
                status,
                summary,
                json.dumps(findings, ensure_ascii=False),
                json.dumps(raw_context_stats, ensure_ascii=False),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def list_llm_audits(limit: int = 25) -> list[dict[str, Any]]:
    with DB_LOCK, get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM llm_audits ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [
        {
            "id": r["id"],
            "audited_at": r["audited_at"],
            "model": r["model"],
            "risk_score": r["risk_score"],
            "status": r["status"],
            "summary": r["summary"],
            "findings": json.loads(r["findings_json"]),
            "context_stats": json.loads(r["raw_context_stats_json"]),
        }
        for r in rows
    ]


def get_llm_audit_by_id(audit_id: int) -> dict[str, Any] | None:
    with DB_LOCK, get_connection() as conn:
        r = conn.execute("SELECT * FROM llm_audits WHERE id = ?", (audit_id,)).fetchone()
    if not r:
        return None
    return {
        "id": r["id"],
        "audited_at": r["audited_at"],
        "model": r["model"],
        "risk_score": r["risk_score"],
        "status": r["status"],
        "summary": r["summary"],
        "findings": json.loads(r["findings_json"]),
        "context_stats": json.loads(r["raw_context_stats_json"]),
    }


def append_llm_chat_message(role: str, content: str, model: str = "") -> int:
    now = utc_now_iso()
    with DB_LOCK, get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO llm_chat_messages (created_at, role, model, content) VALUES (?, ?, ?, ?)",
            (now, role, model, content),
        )
        conn.execute(
            "DELETE FROM llm_chat_messages WHERE id NOT IN (SELECT id FROM llm_chat_messages ORDER BY id DESC LIMIT 80)"
        )
        conn.commit()
        return int(cur.lastrowid)


def list_llm_chat_messages(limit: int = 40) -> list[dict[str, Any]]:
    with DB_LOCK, get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM llm_chat_messages ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [
        {
            "id": r["id"],
            "created_at": r["created_at"],
            "role": r["role"],
            "model": r["model"],
            "content": r["content"],
        }
        for r in reversed(rows)
    ]


def clear_llm_chat_messages() -> int:
    with DB_LOCK, get_connection() as conn:
        cur = conn.execute("DELETE FROM llm_chat_messages")
        conn.commit()
        return cur.rowcount
