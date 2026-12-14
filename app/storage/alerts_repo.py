"""Repositório de alertas deduplicados e histórico de acionamentos do disjuntor."""

from __future__ import annotations

import json
from typing import Any

from .connection import DB_LOCK, get_connection, utc_now_iso


def _row_to_alert(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "rule_id": row["rule_id"],
        "rule_name": row["rule_name"],
        "category": row["category"],
        "severity": row["severity"],
        "target_resource": row["target_resource"],
        "message": row["message"],
        "details": json.loads(row["details_json"]),
        "breaker_action": row["breaker_action"],
        "breaker_status": row["breaker_status"],
        "acknowledged": bool(row["acknowledged"]),
    }


def record_alert(
    *,
    rule_id: str,
    rule_name: str,
    category: str,
    severity: str,
    target_resource: str,
    message: str,
    details: dict[str, Any],
    breaker_action: str,
    breaker_status: str,
) -> int:
    now = utc_now_iso()
    details_str = json.dumps(details, ensure_ascii=False)
    with DB_LOCK, get_connection() as conn:
        existing = conn.execute(
            "SELECT id FROM alerts WHERE rule_id = ? AND target_resource = ? AND acknowledged = 0 ORDER BY id DESC LIMIT 1",
            (rule_id, target_resource),
        ).fetchone()
        if existing:
            alert_id = int(existing["id"])
            conn.execute(
                """
                UPDATE alerts
                SET created_at = ?, rule_name = ?, message = ?, details_json = ?, breaker_action = ?, breaker_status = ?
                WHERE id = ?
                """,
                (now, rule_name, message, details_str, breaker_action, breaker_status, alert_id),
            )
            conn.commit()
            return alert_id

        cur = conn.execute(
            """
            INSERT INTO alerts
            (created_at, rule_id, rule_name, category, severity, target_resource, message, details_json, breaker_action, breaker_status, acknowledged)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                now,
                rule_id,
                rule_name,
                category,
                severity,
                target_resource,
                message,
                details_str,
                breaker_action,
                breaker_status,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_alert_by_id(alert_id: int) -> dict[str, Any] | None:
    with DB_LOCK, get_connection() as conn:
        row = conn.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
    return _row_to_alert(row) if row else None


def list_alerts(limit: int = 100) -> list[dict[str, Any]]:
    with DB_LOCK, get_connection() as conn:
        rows = conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_row_to_alert(r) for r in rows]


def acknowledge_alerts(alert_id: int | None = None) -> int:
    with DB_LOCK, get_connection() as conn:
        if alert_id is None:
            cur = conn.execute("UPDATE alerts SET acknowledged = 1 WHERE acknowledged = 0")
        else:
            cur = conn.execute("UPDATE alerts SET acknowledged = 1 WHERE id = ?", (alert_id,))
        conn.commit()
        return cur.rowcount


def acknowledge_alerts_for_rule(rule_id: str) -> int:
    with DB_LOCK, get_connection() as conn:
        cur = conn.execute(
            "UPDATE alerts SET acknowledged = 1 WHERE rule_id = ? AND acknowledged = 0",
            (rule_id,),
        )
        conn.commit()
        return cur.rowcount


def record_breaker_event(
    *,
    trigger_source: str,
    mode: str,
    action: str,
    target_resource: str,
    success: bool,
    result_message: str,
) -> int:
    now = utc_now_iso()
    with DB_LOCK, get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO breaker_events
            (executed_at, trigger_source, mode, action, target_resource, success, result_message)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                trigger_source,
                mode,
                action,
                target_resource,
                1 if success else 0,
                result_message,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def list_breaker_events(limit: int = 100) -> list[dict[str, Any]]:
    with DB_LOCK, get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM breaker_events ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [
        {
            "id": r["id"],
            "executed_at": r["executed_at"],
            "trigger_source": r["trigger_source"],
            "mode": r["mode"],
            "action": r["action"],
            "target_resource": r["target_resource"],
            "success": bool(r["success"]),
            "result_message": r["result_message"],
        }
        for r in rows
    ]
