"""Fachada pública da camada de persistência SQLite."""

from .alerts_repo import (
    acknowledge_alerts,
    acknowledge_alerts_for_rule,
    get_alert_by_id,
    list_alerts,
    list_breaker_events,
    record_alert,
    record_breaker_event,
)
from .connection import init_db, utc_now_iso
from .llm_repo import (
    append_llm_chat_message,
    clear_llm_chat_messages,
    get_llm_audit_by_id,
    list_llm_audits,
    list_llm_chat_messages,
    save_llm_audit,
)
from .settings_repo import (
    delete_rule,
    get_settings,
    list_rules,
    update_settings,
    upsert_rule,
)
from .telemetry_repo import (
    get_latest_snapshot,
    get_previous_snapshot,
    list_snapshot_history,
    save_snapshot,
)

__all__ = [
    "acknowledge_alerts",
    "acknowledge_alerts_for_rule",
    "append_llm_chat_message",
    "clear_llm_chat_messages",
    "delete_rule",
    "get_alert_by_id",
    "get_latest_snapshot",
    "get_llm_audit_by_id",
    "get_previous_snapshot",
    "get_settings",
    "init_db",
    "list_alerts",
    "list_breaker_events",
    "list_llm_audits",
    "list_llm_chat_messages",
    "list_rules",
    "list_snapshot_history",
    "record_alert",
    "record_breaker_event",
    "save_llm_audit",
    "save_snapshot",
    "update_settings",
    "upsert_rule",
    "utc_now_iso",
]
