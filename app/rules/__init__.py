"""Motor determinístico de regras — avalia snapshots GCP e aciona o Disjuntor."""

from __future__ import annotations

from typing import Any

from app.breaker import execute_breaker_action, notify_security_event
from app.storage import get_previous_snapshot, list_alerts, list_rules, record_alert

from .evaluators import RULE_EVALUATORS, EvalContext
from .provenance import ensure_alert_provenance


def _has_open_alert(existing_alerts: list[dict[str, Any]], rule_id: str, target_resource: str) -> bool:
    return any(
        not a["acknowledged"] and a["rule_id"] == rule_id and a["target_resource"] == target_resource
        for a in existing_alerts
    )


def _build_eval_context(
    posture: dict[str, Any], settings: dict[str, Any], all_rules: list[dict[str, Any]]
) -> EvalContext:
    raw_sa_baseline = settings.get("allowed_sa_roles_baseline", {}) or {}
    sa_roles_baseline = {
        str(k).strip().lower(): {str(r).strip() for r in (v or []) if str(r).strip()}
        for k, v in raw_sa_baseline.items()
    }
    prev_snap = get_previous_snapshot()
    prev_quotas_iam = (prev_snap or {}).get("payload", {}).get("quotas_iam", {}) if prev_snap else {}

    recent_iam_actor: dict[str, str] = {}
    for entry in posture.get("registry", {}).get("audit_entries", []):
        mname = str(entry.get("method", ""))
        if "SetIamPolicy" in mname or "SetIAMPolicy" in mname:
            recent_iam_actor = {
                "principal": entry.get("principal", ""),
                "caller_ip": entry.get("caller_ip", ""),
                "timestamp": entry.get("timestamp", ""),
                "resource": entry.get("resource", ""),
            }
            break

    return EvalContext(
        posture=posture,
        settings=settings,
        allowed_known_vms=set(settings.get("allowed_known_vms", [])),
        allowed_public_buckets=set(settings.get("allowed_public_read_buckets", [])),
        forbidden_apis=set(settings.get("forbidden_enabled_apis", [])),
        allowed_known_snapshots=set(settings.get("allowed_known_snapshots", [])),
        allowed_snapshot_schedules=set(settings.get("allowed_snapshot_schedules", [])),
        authorized_snapshot_principals={
            str(p).strip().lower() for p in settings.get("authorized_snapshot_principals", []) if str(p).strip()
        },
        sa_roles_baseline=sa_roles_baseline,
        prev_sa_roles_map=prev_quotas_iam.get("sa_roles_map", {}) or {},
        prev_google_agents_map=prev_quotas_iam.get("google_agents_roles_map", {}) or {},
        all_rules=all_rules,
        recent_iam_actor=recent_iam_actor,
    )


async def evaluate_posture_and_trip(
    posture: dict[str, Any], settings: dict[str, Any]
) -> list[dict[str, Any]]:
    """Avalia todas as regras habilitadas sobre a coleta atual e aciona o disjuntor se aplicável."""
    all_rules = list_rules()
    active_rules = [r for r in all_rules if r["enabled"]]
    recent_alerts = list_alerts(limit=150)
    ctx = _build_eval_context(posture, settings, all_rules)
    triggered: list[dict[str, Any]] = []

    for rule in active_rules:
        evaluator = RULE_EVALUATORS.get(rule["rule_type"])
        if not evaluator:
            continue

        for target, msg, details, extra_params in evaluator(rule, ctx):
            if _has_open_alert(recent_alerts, rule["id"], target):
                continue

            effective_name = (
                f"API Bloqueada Ativa — {target}"
                if rule["id"] == "rule_forbidden_other_apis"
                else rule["name"]
            )
            enriched_details = (
                ensure_alert_provenance(
                    details=details,
                    category=rule["category"],
                    rule_id=rule["id"],
                    rule_type=rule["rule_type"],
                    target=target,
                    settings=settings,
                )
                if isinstance(details, dict)
                else {"raw_record": details}
            )

            breaker_res = await execute_breaker_action(
                action=rule["action"],
                target_resource=target,
                settings=settings,
                trigger_source=f"RULE:{rule['id']}",
                force_live=False,
                extra_params=extra_params,
            )
            b_status = f"{breaker_res['mode']}: {breaker_res['message']}"
            alert_id = record_alert(
                rule_id=rule["id"],
                rule_name=effective_name,
                category=rule["category"],
                severity=rule["severity"],
                target_resource=target,
                message=msg,
                details=enriched_details,
                breaker_action=rule["action"],
                breaker_status=b_status,
            )
            item = {
                "id": alert_id,
                "rule_id": rule["id"],
                "title": effective_name,
                "severity": rule["severity"],
                "target": target,
                "message": msg,
                "breaker_status": b_status,
                "project_id": settings["project_id"],
                "trigger_source": f"RULE:{rule['id']}",
            }
            triggered.append(item)
            await notify_security_event(settings, "ALERT", item)

    return triggered


__all__ = ["evaluate_posture_and_trip"]
