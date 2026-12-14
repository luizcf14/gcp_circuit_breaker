"""Construção padronizada de metadados de proveniência forense para alertas."""

from __future__ import annotations

from typing import Any


def ensure_alert_provenance(
    *,
    details: dict[str, Any],
    category: str,
    rule_id: str,
    rule_type: str,
    target: str,
    settings: dict[str, Any],
) -> dict[str, Any]:
    """Garante que todo alerta carregue endpoint GCP, módulo coletor e termos de destaque por linha."""
    if "provenance" in details:
        return details

    proj = settings["project_id"]
    proj_num = settings["project_number"]
    default_map: dict[str, tuple[str, str, str, str, list[str]]] = {
        "BUCKETS": (
            "CLOUD_STORAGE_IAM",
            "Política IAM e Configuração do Bucket (Cloud Storage API)",
            f"GET https://storage.googleapis.com/storage/v1/b/{target}/iam",
            "app/collectors/storage_gcs.py :: collect_buckets()",
            [target, "allUsers", "allAuthenticatedUsers", "public_roles", "public_write"],
        ),
        "VMS": (
            "COMPUTE_ENGINE_API",
            "Inventário Agregado do Compute Engine / Firewall VPC",
            f"GET https://compute.googleapis.com/compute/v1/projects/{proj}/aggregated/instances",
            "app/collectors/compute.py :: collect_vms_and_firewalls()",
            [target.split("/")[-1], "RUNNING", "gpus", "0.0.0.0/0"],
        ),
        "APIS": (
            "CLOUD_MONITORING_TIMESERIES",
            "Série Temporal do Cloud Monitoring (serviceruntime/api/request_count)",
            f"GET https://monitoring.googleapis.com/v3/projects/{proj}/timeSeries",
            "app/collectors/apis.py :: collect_api_usage_and_services()",
            [target, "requests_15m", "errors_4xx_15m"],
        ),
        "QUOTAS": (
            "SERVICE_USAGE_QUOTA",
            "Métricas e Overrides de Cota (Service Usage v1beta1)",
            f"GET https://serviceusage.googleapis.com/v1beta1/projects/{proj_num}/services/*/consumerQuotaMetrics",
            "app/collectors/quotas_iam.py :: collect_quotas_and_iam()",
            [target, "effective", "has_override"],
        ),
        "IAM": (
            "GCP_IAM_API",
            "Inspeção de Service Accounts, Chaves JSON e IAM Policy",
            f"POST https://cloudresourcemanager.googleapis.com/v1/projects/{proj}:getIamPolicy",
            "app/collectors/quotas_iam.py :: collect_quotas_and_iam()",
            [target, "user_managed_keys_count", "roles"],
        ),
    }
    sk, stitle, ep, cref, hterms = default_map.get(
        category,
        ("GCP_TELEMETRY", "Coleta de Postura GCP", f"projects/{proj}", "app/collectors", [target]),
    )
    return {
        "raw_record": details,
        "provenance": {
            "source_kind": sk,
            "source_title": stitle,
            "gcp_endpoint": ep,
            "collector_ref": cref,
            "evaluator_ref": f"app/rules/evaluators.py :: {rule_id} ({rule_type})",
            "highlight_terms": hterms,
            "raw_record": details,
        },
    }
