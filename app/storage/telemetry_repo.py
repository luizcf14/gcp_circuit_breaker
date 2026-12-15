"""Repositório de snapshots periódicos da telemetria GCP."""

from __future__ import annotations

import json
from typing import Any

from .connection import DB_LOCK, get_connection, utc_now_iso


def save_snapshot(summary: dict[str, Any], payload: dict[str, Any]) -> int:
    now = utc_now_iso()
    with DB_LOCK, get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO snapshots (captured_at, summary_json, payload_json) VALUES (?, ?, ?)",
            (
                now,
                json.dumps(summary, ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
            ),
        )
        conn.execute(
            "DELETE FROM snapshots WHERE id NOT IN (SELECT id FROM snapshots ORDER BY id DESC LIMIT 250)"
        )
        conn.commit()
        return int(cur.lastrowid)


def get_latest_snapshot() -> dict[str, Any] | None:
    with DB_LOCK, get_connection() as conn:
        rows = conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 5").fetchall()
    if not rows:
        return None
    parsed = [
        {
            "id": r["id"],
            "captured_at": r["captured_at"],
            "summary": json.loads(r["summary_json"]),
            "payload": json.loads(r["payload_json"]),
        }
        for r in rows
    ]
    for snap in parsed:
        s = snap["summary"]
        if s.get("enabled_apis", 0) > 0 or s.get("total_vms", 0) > 0 or s.get("total_buckets", 0) > 0:
            return snap
    return parsed[0]


def get_previous_snapshot() -> dict[str, Any] | None:
    with DB_LOCK, get_connection() as conn:
        row = conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 1 OFFSET 1").fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "captured_at": row["captured_at"],
        "summary": json.loads(row["summary_json"]),
        "payload": json.loads(row["payload_json"]),
    }


def list_snapshot_history(limit: int = 40) -> list[dict[str, Any]]:
    with DB_LOCK, get_connection() as conn:
        rows = conn.execute(
            "SELECT id, captured_at, summary_json FROM snapshots ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "captured_at": r["captured_at"],
            "summary": json.loads(r["summary_json"]),
        }
        for r in reversed(rows)
    ]
