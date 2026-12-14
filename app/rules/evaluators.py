"""Avaliadores determinísticos modulares por tipo de regra (Registry Pattern)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.collectors import is_admin_tier_role

ViolationTuple = tuple[str, str, dict[str, Any], dict[str, Any]]
# (target_resource, message, details, extra_breaker_params)


@dataclass
class EvalContext:
    posture: dict[str, Any]
    settings: dict[str, Any]
    allowed_known_vms: set[str]
    allowed_public_buckets: set[str]
    forbidden_apis: set[str]
    allowed_known_snapshots: set[str]
    allowed_snapshot_schedules: set[str]
    authorized_snapshot_principals: set[str]
    sa_roles_baseline: dict[str, set[str]]
    prev_sa_roles_map: dict[str, list[str]]
    prev_google_agents_map: dict[str, list[str]]
    all_rules: list[dict[str, Any]]
    recent_iam_actor: dict[str, str]


RuleEvaluator = Callable[[dict[str, Any], EvalContext], list[ViolationTuple]]


def _eval_bucket_public_write(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    return [
        (
            b["name"],
            f"Bucket gs://{b['name']} está com permissão PÚBLICA DE ESCRITA ({', '.join(b['public_roles'])})!",
            b,
            {},
        )
        for b in ctx.posture["buckets"]["buckets"]
        if b["public_write"]
    ]


def _eval_bucket_unauthorized_public_read(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    return [
        (
            b["name"],
            f"Bucket gs://{b['name']} está público ({', '.join(b['public_roles'])}) e não consta na lista autorizada.",
            b,
            {},
        )
        for b in ctx.posture["buckets"]["buckets"]
        if b["is_public"] and not b["public_write"] and b["name"] not in ctx.allowed_public_buckets
    ]


def _eval_unknown_vm_running(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    return [
        (
            f"{vm['zone']}/{vm['name']}",
            f"VM desconhecida '{vm['name']}' ({vm['machine_type']}) detectada em execução na zona {vm['zone']}!",
            vm,
            {"zone": vm["zone"]},
        )
        for vm in ctx.posture["compute"]["vms"]
        if vm["name"] not in ctx.allowed_known_vms and vm["status"] == "RUNNING"
    ]


def _eval_vm_has_gpu(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    return [
        (
            f"{vm['zone']}/{vm['name']}",
            f"VM '{vm['name']}' ({vm['zone']}) possui {vm['gpus']} GPU(s) anexada(s) no Compute Engine!",
            vm,
            {"zone": vm["zone"]},
        )
        for vm in ctx.posture["compute"]["vms"]
        if vm["gpus"] > 0 and vm["status"] == "RUNNING"
    ]


def _eval_unauthorized_snapshot(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    params = rule.get("params", {})
    allow_sched = bool(params.get("allow_auto_scheduled", True))
    snap_creators: dict[str, dict[str, str]] = {}
    for entry in ctx.posture.get("registry", {}).get("audit_entries", []):
        mname = str(entry.get("method", ""))
        if "createSnapshot" in mname or "snapshots.insert" in mname:
            rname = str(entry.get("resource", "")).split("/")[-1]
            snap_creators[rname] = {
                "principal": entry.get("principal", ""),
                "caller_ip": entry.get("caller_ip", ""),
                "timestamp": entry.get("timestamp", ""),
            }

    out: list[ViolationTuple] = []
    for sn in ctx.posture["compute"].get("snapshots", []):
        sname = sn["name"]
        if sname in ctx.allowed_known_snapshots:
            continue
        if allow_sched and sn.get("auto_created"):
            pol = sn.get("schedule_policy", "")
            if not ctx.allowed_snapshot_schedules or pol in ctx.allowed_snapshot_schedules:
                continue

        creator_info = snap_creators.get(sname, {})
        creator_email = creator_info.get("principal", "").lower()
        if creator_email and creator_email in ctx.authorized_snapshot_principals:
            continue

        actor_note = (
            f" Criador nos logs: {creator_info['principal']} (IP {creator_info.get('caller_ip', '?')})."
            if creator_info.get("principal")
            else ""
        )
        out.append(
            (
                sname,
                (
                    f"[WARNING] Snapshot manual não autorizado '{sname}' detectado "
                    f"(disco de origem: '{sn.get('source_disk', '?')}', {sn.get('disk_size_gb', 0)} GB, status={sn.get('status')})."
                    f"{actor_note} Risco de clonagem de disco para exfiltração de credenciais."
                ),
                {
                    "snapshot": sn,
                    "creator_audit": creator_info,
                    "provenance": {
                        "source_kind": "COMPUTE_SNAPSHOTS_GUARD",
                        "source_title": "Relé Gerador de Snapshots (Compute Engine Snapshots API + Audit Logs)",
                        "gcp_endpoint": f"GET https://compute.googleapis.com/compute/v1/projects/{ctx.settings['project_id']}/global/snapshots",
                        "collector_ref": "app/collectors/compute.py :: collect_vms_and_firewalls()",
                        "evaluator_ref": f"app/rules/evaluators.py :: {rule['id']} (unauthorized_snapshot_created)",
                        "highlight_terms": [sname, sn.get("source_disk", ""), '"auto_created": false', "principal"],
                        "raw_record": {**sn, **({"audit_creator": creator_info} if creator_info else {})},
                    },
                },
                {},
            )
        )
    return out


def _eval_iam_role_escalation(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    rtype = rule["rule_type"]
    is_admin_rule = rtype == "iam_sudden_admin_role_escalation"
    params = rule.get("params", {})
    admin_kws = params.get("admin_keywords", ["admin"])
    admin_exact = params.get("admin_exact_roles", ["roles/owner", "roles/editor"])
    actor_suffix = (
        f" Último SetIamPolicy nos logs: {ctx.recent_iam_actor['principal']} (IP {ctx.recent_iam_actor.get('caller_ip', '?')})."
        if ctx.recent_iam_actor.get("principal")
        else ""
    )

    out: list[ViolationTuple] = []
    for sa in ctx.posture["quotas_iam"]["service_accounts"]:
        email = sa["email"]
        baseline_roles = ctx.sa_roles_baseline.get(email.lower(), set())
        current_roles = set(sa.get("roles", []))
        unauthorized_roles = sorted(current_roles - baseline_roles)
        if not unauthorized_roles:
            continue

        matched_roles = [
            r for r in unauthorized_roles if is_admin_tier_role(r, admin_kws, admin_exact) == is_admin_rule
        ]
        if not matched_roles:
            continue

        if is_admin_rule and sa.get("disabled") and sa.get("active_user_managed_keys_count", 0) == 0:
            continue

        prev_roles = set(ctx.prev_sa_roles_map.get(email, []))
        sudden_diff = sorted(set(matched_roles) - prev_roles)
        diff_tag = (
            f"adição repentina neste ciclo ({', '.join(sudden_diff)})"
            if sudden_diff and ctx.prev_sa_roles_map
            else f"fora da baseline aprovada ({', '.join(matched_roles)})"
        )
        keys_note = (
            f" Possui {sa.get('active_user_managed_keys_count', 0)} chave(s) JSON ativa(s)."
            if sa.get("user_managed_keys_count", 0) > 0
            else ""
        )

        if is_admin_rule:
            msg_text = (
                f"ESCALADA DE ROLE ADMIN detectada na chave/SA '{email}': {', '.join(matched_roles)} ({diff_tag})."
                f"{keys_note}{actor_suffix} Acionando desativação da chave/Service Account."
            )
        else:
            msg_text = (
                f"Escalada repentina de role crítica detectada na chave/SA '{email}': {', '.join(matched_roles)} ({diff_tag})."
                f"{keys_note}{actor_suffix} Modo apenas alerta (chave mantida ativa para revisão)."
            )

        raw_ev = {
            "service_account": email,
            "disabled": sa.get("disabled", False),
            "active_user_managed_keys_count": sa.get("active_user_managed_keys_count", 0),
            "key_ids": sa.get("key_ids", []),
            "baseline_allowed_roles": sorted(baseline_roles),
            "previous_snapshot_roles": sorted(prev_roles),
            "current_roles": sorted(current_roles),
            "escalated_roles_detected": matched_roles,
            "tier": "ADMIN_TAKEOVER_ROLE" if is_admin_rule else "CRITICAL_SENSITIVE_ROLE",
            **({"recent_set_iam_audit": ctx.recent_iam_actor} if ctx.recent_iam_actor else {}),
        }
        out.append(
            (
                email,
                msg_text,
                {
                    "escalation": raw_ev,
                    "provenance": {
                        "source_kind": "GCP_IAM_ROLE_ESCALATION",
                        "source_title": "Monitor Global de Escalada de Roles IAM (getIamPolicy + ServiceAccounts API)",
                        "gcp_endpoint": f"POST https://cloudresourcemanager.googleapis.com/v1/projects/{ctx.settings['project_id']}:getIamPolicy",
                        "collector_ref": "app/collectors/quotas_iam.py :: collect_quotas_and_iam()",
                        "evaluator_ref": f"app/rules/evaluators.py :: {rule['id']} ({rtype})",
                        "highlight_terms": [
                            email,
                            *matched_roles,
                            "escalated_roles_detected",
                            "baseline_allowed_roles",
                        ],
                        "raw_record": raw_ev,
                    },
                },
                {"escalated_roles": matched_roles, "is_project_sa": sa.get("is_project_sa", True)},
            )
        )

    if ctx.prev_google_agents_map:
        curr_agents = ctx.posture["quotas_iam"].get("google_agents_roles_map", {}) or {}
        for ag_email, ag_roles in curr_agents.items():
            prev_ag = set(ctx.prev_google_agents_map.get(ag_email, []))
            if not prev_ag:
                continue
            added_ag = [
                r for r in sorted(set(ag_roles) - prev_ag) if is_admin_tier_role(r, admin_kws, admin_exact) == is_admin_rule
            ]
            if added_ag:
                out.append(
                    (
                        ag_email,
                        f"Escalada repentina detectada em Service Agent '{ag_email}': novas roles {', '.join(added_ag)} adicionadas fora do padrão anterior!{actor_suffix}",
                        {
                            "service_account": ag_email,
                            "previous_roles": sorted(prev_ag),
                            "current_roles": ag_roles,
                            "escalated_roles_detected": added_ag,
                        },
                        {"escalated_roles": added_ag, "is_project_sa": False},
                    )
                )
    return out


def _eval_sa_user_keys_gt(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    max_keys = int(rule.get("params", {}).get("max_keys", 0))
    return [
        (
            sa["email"],
            f"Service Account '{sa['email']}' possui {sa['user_managed_keys_count']} chave(s) JSON USER_MANAGED (máximo permitido: {max_keys}).",
            sa,
            {},
        )
        for sa in ctx.posture["quotas_iam"]["service_accounts"]
        if sa["user_managed_keys_count"] > max_keys
    ]


def _eval_cloudbuild_dangerous_roles(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    forbidden_roles = set(rule.get("params", {}).get("forbidden_roles", []))
    cb_roles = set(ctx.posture["quotas_iam"]["cloudbuild_roles"])
    bad = sorted(cb_roles.intersection(forbidden_roles))
    if not bad:
        return []
    cb_sa = f"{ctx.settings['project_number']}@cloudbuild.gserviceaccount.com"
    return [
        (
            cb_sa,
            f"Service Account do Cloud Build voltou a receber roles críticas de escalada: {', '.join(bad)}!",
            {"roles": bad},
            {"forbidden_roles": list(forbidden_roles)},
        )
    ]


def _eval_dangerous_firewall_rule(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    blocked_ports = {str(p) for p in rule.get("params", {}).get("blocked_public_ports", ["5432", "3306", "3389"])}
    out: list[ViolationTuple] = []
    for fw in ctx.posture["compute"]["firewalls"]:
        if fw["disabled"] or fw["direction"] != "INGRESS" or "0.0.0.0/0" not in fw.get("source_ranges", []):
            continue
        for allow in fw.get("allowed", []):
            proto = str(allow.get("IPProtocol", "")).lower()
            if proto == "all":
                out.append((fw["name"], f"Regra de firewall '{fw['name']}' está aberta para 0.0.0.0/0 com IPProtocol=ALL!", fw, {}))
                break
            hit_port = next((p for p in allow.get("ports", []) if str(p) in blocked_ports), None)
            if hit_port:
                out.append((fw["name"], f"Regra de firewall '{fw['name']}' expõe a porta crítica {hit_port} para 0.0.0.0/0!", fw, {}))
                break
    return out


def _eval_api_requests_15m_gt(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    params = rule.get("params", {})
    watched = set(params.get("services", []))
    threshold = int(params.get("max_requests_15m", 1500))
    return [
        (
            api["service"],
            f"Surto na API '{api['service']}': {api['requests_15m']} req nos últimos 15 min (limite: {threshold}).",
            api,
            {},
        )
        for api in ctx.posture["apis"]["apis"]
        if api["service"] in watched and api["requests_15m"] > threshold
    ]


def _eval_any_api_requests_15m_gt(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    threshold = int(rule.get("params", {}).get("max_requests_15m", 15000))
    return [
        (
            api["service"],
            f"Volume elevado em '{api['service']}': {api['requests_15m']} req em 15 min (limite: {threshold}).",
            api,
            {},
        )
        for api in ctx.posture["apis"]["apis"]
        if api["requests_15m"] > threshold
    ]


def _eval_api_4xx_15m_gt(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    threshold = int(rule.get("params", {}).get("max_4xx_15m", 250))
    return [
        (
            api["service"],
            f"Tempestade de erros 4xx/403 em '{api['service']}': {api['errors_4xx_15m']} falhas em 15 min (possível enumeração de credenciais).",
            api,
            {},
        )
        for api in ctx.posture["apis"]["apis"]
        if api["errors_4xx_15m"] > threshold
    ]


def _eval_forbidden_api_enabled(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    params = rule.get("params", {})
    enabled_set = set(ctx.posture["apis"]["enabled_services"])
    descriptors = ctx.posture["apis"].get("service_descriptors", {})
    rule_services = params.get("services")
    if rule_services:
        target_forbidden = set(rule_services)
    else:
        # Exclui automaticamente qualquer API que possua seu próprio relé dedicado (mesmo quando esse relé dedicado foi desligado pelo operador!)
        dedicated_services: set[str] = set(params.get("exclude_services", []))
        for other_r in ctx.all_rules:
            if other_r["id"] != rule["id"] and other_r["rule_type"] == "forbidden_api_enabled":
                dedicated_services.update(other_r.get("params", {}).get("services") or [])
        target_forbidden = ctx.forbidden_apis - dedicated_services

    out: list[ViolationTuple] = []
    for bad_api in sorted(enabled_set.intersection(target_forbidden)):
        raw_desc = descriptors.get(
            bad_api,
            {
                "resource_name": f"projects/{ctx.settings['project_id']}/services/{bad_api}",
                "service": bad_api,
                "state": "ENABLED",
            },
        )
        out.append(
            (
                bad_api,
                f"API bloqueada '{bad_api}' foi detectada com state='ENABLED' no projeto '{ctx.settings['project_id']}'.",
                {
                    "service": bad_api,
                    "provenance": {
                        "source_kind": "GCP_SERVICE_USAGE_STATE",
                        "source_title": "Consulta de Estado na Service Usage API (GCP)",
                        "gcp_endpoint": f"GET https://serviceusage.googleapis.com/v1/projects/{ctx.settings['project_id']}/services?filter=state:ENABLED",
                        "collector_ref": "app/collectors/apis.py :: collect_api_usage_and_services()",
                        "evaluator_ref": f"app/rules/evaluators.py :: {rule['id']} (forbidden_api_enabled)",
                        "highlight_terms": [bad_api, '"state": "ENABLED"', "response_item_index"],
                        "raw_record": raw_desc,
                    },
                },
                {},
            )
        )
    return out


def _eval_critical_quota_drift(rule: dict[str, Any], ctx: EvalContext) -> list[ViolationTuple]:
    params = rule.get("params", {})
    q_checks = [
        ("compute.googleapis.com/cpus_all_regions", int(params.get("max_gce_cpus", 32)), None),
        ("compute.googleapis.com/gpus_all_regions", int(params.get("max_gce_gpus", 0)), None),
        ("bigquery.googleapis.com/quota/query/usage", int(params.get("max_bq_daily_mib", 1024)), None),
        ("aiplatform.googleapis.com/online_prediction_requests", int(params.get("max_vertex_usc1_rpm", 6000)), {"region": "us-central1"}),
        ("generativelanguage.googleapis.com/generate_requests_per_model_per_day", int(params.get("max_gemini_daily_rpd", 1500)), None),
    ]
    q_by_metric = {q["metric"]: q for q in ctx.posture["quotas_iam"]["quotas"]}
    out: list[ViolationTuple] = []
    for metric_name, max_cap, dims in q_checks:
        q = q_by_metric.get(metric_name)
        if not q:
            continue
        eff = q.get("effective")
        if eff is not None and (eff == -1 or eff > max_cap):
            out.append(
                (
                    metric_name,
                    f"Teto de cota violado em '{q['label']}': limite atual={eff}, teto máximo permitido={max_cap}.",
                    q,
                    {
                        "service": q["service"],
                        "metric": metric_name,
                        "unit": q["unit"],
                        "target_cap": max_cap,
                        "dimensions": dims,
                    },
                )
            )
    return out


RULE_EVALUATORS: dict[str, RuleEvaluator] = {
    "bucket_public_write": _eval_bucket_public_write,
    "bucket_unauthorized_public_read": _eval_bucket_unauthorized_public_read,
    "unknown_vm_running": _eval_unknown_vm_running,
    "vm_has_gpu": _eval_vm_has_gpu,
    "unauthorized_snapshot_created": _eval_unauthorized_snapshot,
    "iam_sudden_admin_role_escalation": _eval_iam_role_escalation,
    "iam_sudden_critical_role_escalation": _eval_iam_role_escalation,
    "sa_user_keys_gt": _eval_sa_user_keys_gt,
    "cloudbuild_dangerous_roles": _eval_cloudbuild_dangerous_roles,
    "dangerous_firewall_rule": _eval_dangerous_firewall_rule,
    "api_requests_15m_gt": _eval_api_requests_15m_gt,
    "any_api_requests_15m_gt": _eval_any_api_requests_15m_gt,
    "api_4xx_15m_gt": _eval_api_4xx_15m_gt,
    "forbidden_api_enabled": _eval_forbidden_api_enabled,
    "critical_quota_drift": _eval_critical_quota_drift,
}
