"""Gerenciamento de conexão SQLite thread-safe, criação de tabelas e migrações automáticas."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone

from app.core import DB_PATH, DEFAULT_RULES, DEFAULT_SETTINGS

DB_LOCK = threading.Lock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Cria as tabelas caso não existam, popula defaults e executa migrações de regras/alertas."""
    with DB_LOCK, get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS rules (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                category TEXT NOT NULL,
                rule_type TEXT NOT NULL,
                params_json TEXT NOT NULL,
                severity TEXT NOT NULL,
                action TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                captured_at TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                rule_id TEXT NOT NULL,
                rule_name TEXT NOT NULL,
                category TEXT NOT NULL,
                severity TEXT NOT NULL,
                target_resource TEXT NOT NULL,
                message TEXT NOT NULL,
                details_json TEXT NOT NULL,
                breaker_action TEXT NOT NULL,
                breaker_status TEXT NOT NULL,
                acknowledged INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS breaker_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                executed_at TEXT NOT NULL,
                trigger_source TEXT NOT NULL,
                mode TEXT NOT NULL,
                action TEXT NOT NULL,
                target_resource TEXT NOT NULL,
                success INTEGER NOT NULL,
                result_message TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS llm_audits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                audited_at TEXT NOT NULL,
                model TEXT NOT NULL,
                risk_score INTEGER NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL,
                findings_json TEXT NOT NULL,
                raw_context_stats_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS llm_chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                role TEXT NOT NULL,
                model TEXT NOT NULL,
                content TEXT NOT NULL
            );
            """
        )

        now = utc_now_iso()
        for key, val in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                (key, json.dumps(val, ensure_ascii=False), now),
            )

        # Remove regras legadas substituídas por relés granulares e universais
        conn.execute(
            """
            DELETE FROM rules
            WHERE id IN (
                'rule_forbidden_api_enabled',
                'rule_api_spike_ai',
                'rule_sa_user_managed_keys',
                'rule_cloudbuild_privesc_roles'
            )
            """
        )
        conn.execute(
            """
            UPDATE alerts
            SET acknowledged = 1
            WHERE acknowledged = 0
              AND rule_id IN ('rule_sa_user_managed_keys', 'rule_cloudbuild_privesc_roles')
            """
        )

        for rule in DEFAULT_RULES:
            conn.execute(
                """
                INSERT OR IGNORE INTO rules
                (id, name, description, category, rule_type, params_json, severity, action, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule["id"],
                    rule["name"],
                    rule["description"],
                    rule["category"],
                    rule["rule_type"],
                    json.dumps(rule["params"], ensure_ascii=False),
                    rule["severity"],
                    rule["action"],
                    1 if rule.get("enabled", True) else 0,
                    now,
                ),
            )

        conn.execute(
            """
            UPDATE alerts
            SET rule_id = 'rule_forbidden_cloudbuild',
                rule_name = 'API Bloqueada Ativa — Cloud Build'
            WHERE rule_id = 'rule_forbidden_api_enabled' AND target_resource = 'cloudbuild.googleapis.com'
            """
        )
        conn.execute(
            """
            UPDATE alerts
            SET rule_id = 'rule_forbidden_airquality',
                rule_name = 'API Bloqueada Ativa — Air Quality API'
            WHERE rule_id = 'rule_forbidden_api_enabled' AND target_resource = 'airquality.googleapis.com'
            """
        )
        conn.execute(
            """
            UPDATE alerts
            SET acknowledged = 1
            WHERE acknowledged = 0
              AND id NOT IN (
                  SELECT MAX(id) FROM alerts WHERE acknowledged = 0 GROUP BY rule_id, target_resource
              )
            """
        )
        conn.commit()
