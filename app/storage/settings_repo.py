"""Repositório de configurações globais (settings) e regras determinísticas (rules)."""

from __future__ import annotations

import json
from typing import Any

from app.core import DEFAULT_SETTINGS

from .connection import DB_LOCK, get_connection, utc_now_iso


def get_settings() -> dict[str, Any]:
    with DB_LOCK, get_connection() as conn:
        rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
    out = dict(DEFAULT_SETTINGS)
    for row in rows:
        out[row["key"]] = json.loads(row["value_json"])
    return out


def update_settings(patch: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with DB_LOCK, get_connection() as conn:
        for key, val in patch.items():
            if key in DEFAULT_SETTINGS and val is not None:
                conn.execute(
                    """
                    INSERT INTO settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                    """,
                    (key, json.dumps(val, ensure_ascii=False), now),
                )
        conn.commit()
    return get_settings()


def list_rules() -> list[dict[str, Any]]:
    with DB_LOCK, get_connection() as conn:
        rows = conn.execute("SELECT * FROM rules ORDER BY category, id").fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "description": r["description"],
            "category": r["category"],
            "rule_type": r["rule_type"],
            "params": json.loads(r["params_json"]),
            "severity": r["severity"],
            "action": r["action"],
            "enabled": bool(r["enabled"]),
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


def upsert_rule(rule: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with DB_LOCK, get_connection() as conn:
        conn.execute(
            """
            INSERT INTO rules
            (id, name, description, category, rule_type, params_json, severity, action, enabled, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                description=excluded.description,
                category=excluded.category,
                rule_type=excluded.rule_type,
                params_json=excluded.params_json,
                severity=excluded.severity,
                action=excluded.action,
                enabled=excluded.enabled,
                updated_at=excluded.updated_at
            """,
            (
                rule["id"],
                rule["name"],
                rule.get("description", ""),
                rule["category"],
                rule["rule_type"],
                json.dumps(rule.get("params", {}), ensure_ascii=False),
                rule["severity"],
                rule["action"],
                1 if rule.get("enabled", True) else 0,
                now,
            ),
        )
        conn.commit()
    return next(r for r in list_rules() if r["id"] == rule["id"])


def delete_rule(rule_id: str) -> bool:
    with DB_LOCK, get_connection() as conn:
        cur = conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
        conn.commit()
        return cur.rowcount > 0
