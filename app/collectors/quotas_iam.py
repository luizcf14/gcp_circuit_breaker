"""Coletor de Consumer Quota Overrides (Hard Caps), Service Accounts, Roles IAM e API Keys."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import urllib.parse
from typing import Any

import httpx

from .gcp_client import get_json, post_json

QUOTA_SERVICES = [
    "compute.googleapis.com",
    "run.googleapis.com",
    "bigquery.googleapis.com",
    "earthengine.googleapis.com",
    "generativelanguage.googleapis.com",
    "aiplatform.googleapis.com",
    "maps-backend.googleapis.com",
    "geocoding-backend.googleapis.com",
]


def is_admin_tier_role(
    role_name: str,
    admin_keywords: list[str] | None = None,
    admin_exact_roles: list[str] | None = None,
) -> bool:
    """Classifica se uma role IAM é de nível ADMIN / Owner / Editor (altamente problemática)."""
    base_role = role_name.split(" ")[0].strip().lower()
    exact = {r.lower() for r in (admin_exact_roles or ["roles/owner", "roles/editor"])}
    kws = [k.lower() for k in (admin_keywords or ["admin"])]
    return base_role in exact or any(k in base_role for k in kws)


async def collect_quotas_and_iam(
    client: httpx.AsyncClient, headers: dict[str, str], project_id: str, project_number: str
) -> dict[str, Any]:
    """Verifica os Consumer Quota Overrides críticos, chaves USER_MANAGED, roles de todas as SAs/chaves e API Keys."""

    async def _fetch_svc_quotas(svc: str) -> tuple[str, Any]:
        url = f"https://serviceusage.googleapis.com/v1beta1/projects/{project_number}/services/{svc}/consumerQuotaMetrics"
        _, data = await get_json(client, url, headers, params={"view": "FULL", "pageSize": 100})
        return svc, data

    sa_url = f"https://iam.googleapis.com/v1/projects/{project_id}/serviceAccounts"
    ak_url = f"https://apikeys.googleapis.com/v2/projects/{project_id}/locations/global/keys"
    iam_url = f"https://cloudresourcemanager.googleapis.com/v1/projects/{project_id}:getIamPolicy"

    results = await asyncio.gather(
        *[_fetch_svc_quotas(s) for s in QUOTA_SERVICES],
        get_json(client, sa_url, headers, params={"pageSize": 100}),
        get_json(client, ak_url, headers),
        post_json(client, iam_url, headers, {}),
    )

    quota_maps = dict(results[: len(QUOTA_SERVICES)])
    st_sa, sa_data = results[len(QUOTA_SERVICES)]
    st_ak, ak_data = results[len(QUOTA_SERVICES) + 1]
    st_iam, iam_data = results[len(QUOTA_SERVICES) + 2]

    def _find_limit(svc: str, metric_name: str, unit: str | None = None, region: str | None = None) -> dict[str, Any]:
        doc = quota_maps.get(svc)
        if not isinstance(doc, dict):
            return {"effective": None, "default": None, "has_override": False}
        for metric_item in doc.get("metrics", []):
            if metric_item.get("metric") == metric_name:
                for lim in metric_item.get("consumerQuotaLimits", []):
                    if unit and lim.get("unit") != unit:
                        continue
                    for bucket in lim.get("quotaBuckets", []):
                        dims = bucket.get("dimensions") or {}
                        if (region is None and not dims) or (region is not None and dims.get("region") == region):
                            eff = bucket.get("effectiveLimit")
                            has_ov = "consumerOverride" in bucket
                            return {
                                "effective": int(eff) if eff is not None else (0 if has_ov else None),
                                "default": int(bucket["defaultLimit"]) if bucket.get("defaultLimit") is not None else None,
                                "has_override": has_ov,
                            }
        return {"effective": None, "default": None, "has_override": False}

    key_quotas = [
        {
            "label": "Compute Engine — vCPUs Totais",
            "service": "compute.googleapis.com",
            "metric": "compute.googleapis.com/cpus_all_regions",
            "unit": "1/{project}",
            "scope": "global",
            **_find_limit("compute.googleapis.com", "compute.googleapis.com/cpus_all_regions", "1/{project}"),
        },
        {
            "label": "Compute Engine — GPUs Totais",
            "service": "compute.googleapis.com",
            "metric": "compute.googleapis.com/gpus_all_regions",
            "unit": "1/{project}",
            "scope": "global",
            **_find_limit("compute.googleapis.com", "compute.googleapis.com/gpus_all_regions", "1/{project}"),
        },
        {
            "label": "Cloud Run — GPUs L4 (europe-west4)",
            "service": "run.googleapis.com",
            "metric": "run.googleapis.com/nvidia_l4_gpu_allocation_no_zonal_redundancy",
            "unit": "1/min/{project}/{region}",
            "scope": "europe-west4",
            **_find_limit(
                "run.googleapis.com",
                "run.googleapis.com/nvidia_l4_gpu_allocation_no_zonal_redundancy",
                "1/min/{project}/{region}",
                region="europe-west4",
            ),
        },
        {
            "label": "BigQuery — Bytes Escaneados / Dia (MiB)",
            "service": "bigquery.googleapis.com",
            "metric": "bigquery.googleapis.com/quota/query/usage",
            "unit": "1/d/{project}",
            "scope": "global",
            **_find_limit("bigquery.googleapis.com", "bigquery.googleapis.com/quota/query/usage", "1/d/{project}"),
        },
        {
            "label": "Earth Engine — EECU Diário (segundos)",
            "service": "earthengine.googleapis.com",
            "metric": "earthengine.googleapis.com/daily_eecu_usage_time",
            "unit": "1/d/{project}",
            "scope": "global",
            **_find_limit("earthengine.googleapis.com", "earthengine.googleapis.com/daily_eecu_usage_time", "1/d/{project}"),
        },
        {
            "label": "Gemini API — Generate Requests / Dia / Modelo",
            "service": "generativelanguage.googleapis.com",
            "metric": "generativelanguage.googleapis.com/generate_requests_per_model_per_day",
            "unit": "1/d/{project}/{model}",
            "scope": "por modelo",
            **_find_limit(
                "generativelanguage.googleapis.com",
                "generativelanguage.googleapis.com/generate_requests_per_model_per_day",
                "1/d/{project}/{model}",
            ),
        },
        {
            "label": "Gemini API — Embeddings / Minuto",
            "service": "generativelanguage.googleapis.com",
            "metric": "generativelanguage.googleapis.com/embed_content_requests",
            "unit": "1/min/{project}/{region}",
            "scope": "por região",
            **_find_limit(
                "generativelanguage.googleapis.com",
                "generativelanguage.googleapis.com/embed_content_requests",
                "1/min/{project}/{region}",
            ),
        },
        {
            "label": "Maps 2D — Requisições / Dia",
            "service": "maps-backend.googleapis.com",
            "metric": "maps-backend.googleapis.com/billable_default",
            "unit": "1/d/{project}",
            "scope": "global",
            **_find_limit("maps-backend.googleapis.com", "maps-backend.googleapis.com/billable_default", "1/d/{project}"),
        },
        {
            "label": "Geocoding — Requisições / Dia",
            "service": "geocoding-backend.googleapis.com",
            "metric": "geocoding-backend.googleapis.com/billable_default",
            "unit": "1/d/{project}",
            "scope": "global",
            **_find_limit("geocoding-backend.googleapis.com", "geocoding-backend.googleapis.com/billable_default", "1/d/{project}"),
        },
    ]

    v_pred_url = (
        f"https://serviceusage.googleapis.com/v1beta1/projects/{project_number}/services/"
        "aiplatform.googleapis.com/consumerQuotaMetrics/"
        + urllib.parse.quote("aiplatform.googleapis.com/online_prediction_requests", safe="")
    )
    st_vp, vp_data = await get_json(client, v_pred_url, headers, params={"view": "FULL"})
    vertex_usc1_eff: int | None = None
    vertex_global_eff: int | None = None
    vertex_has_ov = False
    if st_vp == 200 and isinstance(vp_data, dict):
        for lim in vp_data.get("consumerQuotaLimits", []):
            for bucket in lim.get("quotaBuckets", []):
                dims = bucket.get("dimensions") or {}
                has_ov = "consumerOverride" in bucket
                val = int(bucket["effectiveLimit"]) if bucket.get("effectiveLimit") is not None else (0 if has_ov else None)
                if not dims:
                    vertex_global_eff = val
                elif dims.get("region") == "us-central1":
                    vertex_usc1_eff = val
                    vertex_has_ov = has_ov

    key_quotas.insert(
        5,
        {
            "label": "Vertex AI — Online Prediction (us-central1 / min)",
            "service": "aiplatform.googleapis.com",
            "metric": "aiplatform.googleapis.com/online_prediction_requests",
            "unit": "1/min/{project}/{region}",
            "scope": "us-central1 (outras=0)",
            "effective": vertex_usc1_eff,
            "default": 30000,
            "has_override": vertex_has_ov,
            "other_regions_effective": vertex_global_eff,
        },
    )

    project_roles_by_sa: dict[str, set[str]] = {}
    google_agents_roles_map: dict[str, list[str]] = {}

    def _is_google_internal_agent(email: str) -> bool:
        e = email.lower()
        return e.startswith(f"service-{project_number}@") or e == f"{project_number}@cloudservices.gserviceaccount.com"

    if st_iam == 200 and isinstance(iam_data, dict):
        for bind in iam_data.get("bindings", []):
            role = bind.get("role", "")
            if not role:
                continue
            for member in bind.get("members", []):
                if member.startswith("serviceAccount:"):
                    sa_email = member.split(":", 1)[1].strip()
                    if sa_email and ".svc.id.goog[" not in sa_email:
                        project_roles_by_sa.setdefault(sa_email, set()).add(role)

    for sa_email, rset in project_roles_by_sa.items():
        if _is_google_internal_agent(sa_email):
            google_agents_roles_map[sa_email] = sorted(rset)

    accounts = sa_data.get("accounts", []) if st_sa == 200 and isinstance(sa_data, dict) else []
    sem = asyncio.Semaphore(12)

    async def _check_sa_keys_and_policy(sa: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[str, str]]]:
        async with sem:
            (kst, kd), (pst, pd) = await asyncio.gather(
                get_json(
                    client,
                    f"https://iam.googleapis.com/v1/{sa['name']}/keys",
                    headers,
                    params={"keyTypes": "USER_MANAGED"},
                ),
                post_json(
                    client,
                    f"https://iam.googleapis.com/v1/{sa['name']}:getIamPolicy",
                    headers,
                    {},
                ),
            )
        raw_keys = kd.get("keys", []) if kst == 200 and isinstance(kd, dict) else []
        parsed_keys = [
            {
                "id": k.get("name", "").split("/")[-1],
                "name": k.get("name", ""),
                "disabled": bool(k.get("disabled", False)),
                "valid_after_time": k.get("validAfterTime", ""),
            }
            for k in raw_keys
        ]
        active_keys = sum(1 for pk in parsed_keys if not pk["disabled"])
        target_email = sa.get("email", "")
        is_disabled = bool(sa.get("disabled", False))

        cross_grants: list[tuple[str, str]] = []
        if pst == 200 and isinstance(pd, dict):
            for bind in pd.get("bindings", []):
                rname = bind.get("role", "")
                if not rname:
                    continue
                for member in bind.get("members", []):
                    if not member.startswith("serviceAccount:"):
                        continue
                    actor_email = member.split(":", 1)[1].strip()
                    if (
                        not actor_email
                        or ".svc.id.goog[" in actor_email
                        or actor_email == "earth-engine-public-apps@appspot.gserviceaccount.com"
                        or _is_google_internal_agent(actor_email)
                        or (actor_email == target_email and is_disabled)
                    ):
                        continue
                    cross_grants.append((actor_email, f"{rname} [em {target_email}]"))

        return (
            {
                "email": target_email,
                "display_name": sa.get("displayName", ""),
                "disabled": is_disabled,
                "is_project_sa": True,
                "user_managed_keys_count": len(parsed_keys),
                "active_user_managed_keys_count": active_keys,
                "disabled_user_managed_keys_count": len(parsed_keys) - active_keys,
                "key_ids": [pk["id"] for pk in parsed_keys],
                "keys": parsed_keys,
            },
            cross_grants,
        )

    checked_pairs = list(await asyncio.gather(*[_check_sa_keys_and_policy(a) for a in accounts]))
    sa_by_email: dict[str, dict[str, Any]] = {}
    cross_roles_by_sa: dict[str, set[str]] = {}
    for sa_obj, cgrants in checked_pairs:
        sa_by_email[sa_obj["email"]] = sa_obj
        for actor_email, scoped_role in cgrants:
            cross_roles_by_sa.setdefault(actor_email, set()).add(scoped_role)

    cb_email = f"{project_number}@cloudbuild.gserviceaccount.com"
    extra_emails = (set(project_roles_by_sa.keys()) | set(cross_roles_by_sa.keys()) | {cb_email}) - set(sa_by_email.keys())
    for ext_email in sorted(extra_emails):
        if _is_google_internal_agent(ext_email):
            continue
        sa_by_email[ext_email] = {
            "email": ext_email,
            "display_name": "Cloud Build Default SA" if ext_email == cb_email else "Service Account Externa / Gerenciada",
            "disabled": False,
            "is_project_sa": False,
            "user_managed_keys_count": 0,
            "active_user_managed_keys_count": 0,
            "disabled_user_managed_keys_count": 0,
            "key_ids": [],
            "keys": [],
        }

    sa_list: list[dict[str, Any]] = []
    sa_roles_map: dict[str, list[str]] = {}
    for email, sa_obj in sa_by_email.items():
        combined_roles = sorted(project_roles_by_sa.get(email, set()) | cross_roles_by_sa.get(email, set()))
        sa_obj["roles"] = combined_roles
        sa_obj["admin_roles"] = [r for r in combined_roles if is_admin_tier_role(r)]
        sa_obj["other_roles"] = [r for r in combined_roles if not is_admin_tier_role(r)]
        sa_roles_map[email] = combined_roles
        sa_list.append(sa_obj)

    sa_list.sort(
        key=lambda x: (
            0 if x["admin_roles"] else (1 if x["roles"] else 2),
            1 if x["disabled"] else 0,
            x["email"],
        )
    )
    total_user_keys = sum(s["active_user_managed_keys_count"] for s in sa_list)

    api_keys: list[dict[str, Any]] = []
    raw_keys_list: list[dict[str, Any]] = []
    if st_ak == 200 and isinstance(ak_data, dict):
        raw_keys_list = ak_data.get("keys", [])
    else:
        gcloud_bin = shutil.which("gcloud.cmd") or shutil.which("gcloud")
        if gcloud_bin:
            try:
                ak_proc = await asyncio.to_thread(
                    subprocess.run,
                    [
                        gcloud_bin,
                        "services",
                        "api-keys",
                        "list",
                        f"--project={project_id}",
                        "--format=json",
                        "--limit=50",
                        "--quiet",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if ak_proc.returncode == 0 and ak_proc.stdout.strip():
                    raw_keys_list = json.loads(ak_proc.stdout)
            except Exception:
                pass

    for key_obj in raw_keys_list:
        targets = [t.get("service", "") for t in key_obj.get("restrictions", {}).get("apiTargets", [])]
        api_keys.append(
            {
                "uid": key_obj.get("uid", ""),
                "display_name": key_obj.get("displayName", ""),
                "create_time": key_obj.get("createTime", ""),
                "restricted_services": targets,
                "is_unrestricted": len(targets) == 0,
            }
        )

    return {
        "quotas": key_quotas,
        "service_accounts_total": len(sa_list),
        "service_accounts_active": sum(1 for s in sa_list if not s["disabled"]),
        "user_managed_keys_total": total_user_keys,
        "service_accounts": sa_list,
        "sa_roles_map": sa_roles_map,
        "google_agents_roles_map": google_agents_roles_map,
        "api_keys": api_keys,
        "cloudbuild_roles": sorted(project_roles_by_sa.get(cb_email, set())),
    }
