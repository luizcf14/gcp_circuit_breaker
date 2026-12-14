"""Handlers individuais de contenção e rearme do Disjuntor GCP (Dispatch Table)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

from .deny_policies import SNAPSHOT_DENY_POLICY_ID, enforce_snapshot_deny_policy


@dataclass
class ActionContext:
    client: httpx.AsyncClient
    headers: dict[str, str]
    project_id: str
    project_number: str
    target: str
    settings: dict[str, Any]
    params: dict[str, Any]


ActionHandler = Callable[[ActionContext], Awaitable[tuple[bool, str]]]


async def _disable_api(ctx: ActionContext) -> tuple[bool, str]:
    svc = ctx.target.strip()
    url = f"https://serviceusage.googleapis.com/v1/projects/{ctx.project_id}/services/{svc}:disable"
    resp = await ctx.client.post(
        url,
        headers=ctx.headers,
        json={"disableDependentServices": False, "checkIfServiceHasUsage": "SKIP"},
    )
    ok = resp.status_code == 200
    return ok, (f"API '{svc}' desligada (OFF) com sucesso." if ok else f"Falha HTTP {resp.status_code}: {resp.text[:300]}")


async def _enable_api(ctx: ActionContext) -> tuple[bool, str]:
    svc = ctx.target.strip()
    url = f"https://serviceusage.googleapis.com/v1/projects/{ctx.project_id}/services/{svc}:enable"
    resp = await ctx.client.post(url, headers=ctx.headers, json={})
    ok = resp.status_code == 200
    return ok, (f"API '{svc}' ligada (ON) com sucesso." if ok else f"Falha HTTP {resp.status_code}: {resp.text[:300]}")


def _split_zone_vm(target: str, params: dict[str, Any]) -> tuple[str, str]:
    if "/" in target:
        return target.split("/", 1)
    return params.get("zone", "us-central1-a"), target


async def _stop_vm(ctx: ActionContext) -> tuple[bool, str]:
    zone, vm_name = _split_zone_vm(ctx.target, ctx.params)
    url = f"https://compute.googleapis.com/compute/v1/projects/{ctx.project_id}/zones/{zone}/instances/{vm_name}/stop"
    resp = await ctx.client.post(url, headers=ctx.headers)
    ok = resp.status_code in (200, 202)
    return ok, (
        f"VM '{vm_name}' ({zone}) desligada (OFF) — comando STOP enviado."
        if ok
        else f"Falha HTTP {resp.status_code}: {resp.text[:300]}"
    )


async def _start_vm(ctx: ActionContext) -> tuple[bool, str]:
    zone, vm_name = _split_zone_vm(ctx.target, ctx.params)
    url = f"https://compute.googleapis.com/compute/v1/projects/{ctx.project_id}/zones/{zone}/instances/{vm_name}/start"
    resp = await ctx.client.post(url, headers=ctx.headers)
    ok = resp.status_code in (200, 202)
    return ok, (
        f"VM '{vm_name}' ({zone}) ligada (ON) — comando START enviado."
        if ok
        else f"Falha HTTP {resp.status_code}: {resp.text[:300]}"
    )


async def _close_bucket_public(ctx: ActionContext) -> tuple[bool, str]:
    bname = ctx.target.replace("gs://", "").strip("/")
    iam_url = f"https://storage.googleapis.com/storage/v1/b/{bname}/iam"
    r_get = await ctx.client.get(iam_url, headers=ctx.headers)
    if r_get.status_code == 200:
        iam_doc = r_get.json()
        cleaned_bindings = []
        for bind in iam_doc.get("bindings", []):
            members = [
                m for m in bind.get("members", []) if m not in ("allUsers", "allAuthenticatedUsers")
            ]
            if members:
                bind["members"] = members
                cleaned_bindings.append(bind)
        iam_doc["bindings"] = cleaned_bindings
        await ctx.client.put(iam_url, headers=ctx.headers, json=iam_doc)

    b_url = f"https://storage.googleapis.com/storage/v1/b/{bname}"
    r_pap = await ctx.client.patch(
        b_url,
        headers=ctx.headers,
        json={"iamConfiguration": {"publicAccessPrevention": "enforced"}},
    )
    ok = r_pap.status_code == 200
    return ok, (
        f"Bucket 'gs://{bname}' trancado: removidos allUsers/allAuthenticatedUsers e ativado Public Access Prevention = enforced."
        if ok
        else f"Falha ao aplicar PAP em gs://{bname} (HTTP {r_pap.status_code}): {r_pap.text[:300]}"
    )


async def _delete_sa_user_keys(ctx: ActionContext) -> tuple[bool, str]:
    sa_email = ctx.target.strip()
    k_url = f"https://iam.googleapis.com/v1/projects/{ctx.project_id}/serviceAccounts/{sa_email}/keys"
    rk = await ctx.client.get(k_url, headers=ctx.headers, params={"keyTypes": "USER_MANAGED"})
    if rk.status_code != 200:
        return False, f"Falha ao listar chaves de {sa_email}: HTTP {rk.status_code}"
    deleted = 0
    for key_obj in rk.json().get("keys", []):
        rd = await ctx.client.delete(f"https://iam.googleapis.com/v1/{key_obj['name']}", headers=ctx.headers)
        if rd.status_code == 200:
            deleted += 1
    return True, f"Revogadas {deleted} chave(s) USER_MANAGED da SA '{sa_email}'."


async def _disable_sa_and_keys(ctx: ActionContext) -> tuple[bool, str]:
    sa_email = ctx.target.strip()
    k_url = f"https://iam.googleapis.com/v1/projects/{ctx.project_id}/serviceAccounts/{sa_email}/keys"
    disabled_keys = 0
    rk = await ctx.client.get(k_url, headers=ctx.headers, params={"keyTypes": "USER_MANAGED"})
    if rk.status_code == 200:
        for key_obj in rk.json().get("keys", []):
            if not key_obj.get("disabled", False):
                rdis = await ctx.client.post(
                    f"https://iam.googleapis.com/v1/{key_obj['name']}:disable",
                    headers=ctx.headers,
                    json={},
                )
                if rdis.status_code == 200:
                    disabled_keys += 1

    sa_dis_url = f"https://iam.googleapis.com/v1/projects/{ctx.project_id}/serviceAccounts/{sa_email}:disable"
    resp = await ctx.client.post(sa_dis_url, headers=ctx.headers, json={})
    if resp.status_code == 200:
        return True, (
            f"Chave/Service Account '{sa_email}' DESATIVADA (OFF) com sucesso "
            f"({disabled_keys} chave(s) USER_MANAGED desativada(s) + identidade bloqueada)."
        )

    # Fallback para SAs externas/gerenciadas (ex.: @cloudbuild.gserviceaccount.com)
    escalated = {r.split(" ")[0].strip() for r in ctx.params.get("escalated_roles", []) if str(r).strip()}
    member_ref = f"serviceAccount:{sa_email}"
    get_url = f"https://cloudresourcemanager.googleapis.com/v1/projects/{ctx.project_id}:getIamPolicy"
    set_url = f"https://cloudresourcemanager.googleapis.com/v1/projects/{ctx.project_id}:setIamPolicy"
    rp = await ctx.client.post(get_url, headers=ctx.headers, json={})
    if rp.status_code == 200:
        policy = rp.json()
        removed = []
        for bind in policy.get("bindings", []):
            b_role = bind.get("role", "")
            should_strip = (b_role in escalated) if escalated else (
                b_role in ("roles/owner", "roles/editor") or "admin" in b_role.lower()
            )
            if should_strip and member_ref in bind.get("members", []):
                bind["members"] = [m for m in bind["members"] if m != member_ref]
                removed.append(b_role)
        if removed:
            rs = await ctx.client.post(set_url, headers=ctx.headers, json={"policy": policy})
            ok = rs.status_code == 200
            return ok, (
                f"SA gerenciada/externa '{sa_email}' não suporta :disable direto; roles ADMIN {removed} revogadas imediatamente da política IAM."
                if ok
                else f"Falha ao revogar roles ADMIN de '{sa_email}' (HTTP {rs.status_code}): {rs.text[:260]}"
            )
    return False, f"Falha ao desativar '{sa_email}' (HTTP {resp.status_code}): {resp.text[:260]}"


async def _strip_sa_escalated_roles(ctx: ActionContext) -> tuple[bool, str]:
    sa_email = ctx.target.strip()
    member_ref = f"serviceAccount:{sa_email}"
    roles_to_remove = {r.split(" ")[0].strip() for r in ctx.params.get("escalated_roles", []) if str(r).strip()}
    get_url = f"https://cloudresourcemanager.googleapis.com/v1/projects/{ctx.project_id}:getIamPolicy"
    set_url = f"https://cloudresourcemanager.googleapis.com/v1/projects/{ctx.project_id}:setIamPolicy"
    rp = await ctx.client.post(get_url, headers=ctx.headers, json={})
    if rp.status_code != 200:
        return False, f"Falha GetIamPolicy HTTP {rp.status_code}"
    policy = rp.json()
    removed = []
    for bind in policy.get("bindings", []):
        b_role = bind.get("role", "")
        if member_ref in bind.get("members", []) and (not roles_to_remove or b_role in roles_to_remove):
            bind["members"] = [m for m in bind["members"] if m != member_ref]
            removed.append(b_role)
    rs = await ctx.client.post(set_url, headers=ctx.headers, json={"policy": policy})
    ok = rs.status_code == 200
    return ok, (
        f"Roles escaladas {removed} removidas de '{sa_email}'."
        if ok
        else f"Falha SetIamPolicy HTTP {rs.status_code}: {rs.text[:260]}"
    )


async def _disable_service_account(ctx: ActionContext) -> tuple[bool, str]:
    sa_email = ctx.target.strip()
    url = f"https://iam.googleapis.com/v1/projects/{ctx.project_id}/serviceAccounts/{sa_email}:disable"
    resp = await ctx.client.post(url, headers=ctx.headers, json={})
    ok = resp.status_code == 200
    return ok, (f"Service Account '{sa_email}' desligada (OFF)." if ok else f"Falha HTTP {resp.status_code}: {resp.text[:300]}")


async def _enable_service_account(ctx: ActionContext) -> tuple[bool, str]:
    sa_email = ctx.target.strip()
    url = f"https://iam.googleapis.com/v1/projects/{ctx.project_id}/serviceAccounts/{sa_email}:enable"
    resp = await ctx.client.post(url, headers=ctx.headers, json={})
    ok = resp.status_code == 200
    return ok, (f"Service Account '{sa_email}' ligada (ON)." if ok else f"Falha HTTP {resp.status_code}: {resp.text[:300]}")


async def _strip_cloudbuild_roles(ctx: ActionContext) -> tuple[bool, str]:
    cb_email = f"{ctx.project_number}@cloudbuild.gserviceaccount.com"
    default_forbidden = [
        "roles/compute.admin",
        "roles/iam.serviceAccountUser",
        "roles/iam.serviceAccountTokenCreator",
        "roles/editor",
        "roles/owner",
    ]
    sub_ctx = ActionContext(
        client=ctx.client,
        headers=ctx.headers,
        project_id=ctx.project_id,
        project_number=ctx.project_number,
        target=cb_email,
        settings=ctx.settings,
        params={"escalated_roles": ctx.params.get("forbidden_roles", default_forbidden)},
    )
    return await _strip_sa_escalated_roles(sub_ctx)


async def _disable_firewall_rule(ctx: ActionContext) -> tuple[bool, str]:
    fw_name = ctx.target.strip()
    url = f"https://compute.googleapis.com/compute/v1/projects/{ctx.project_id}/global/firewalls/{fw_name}"
    resp = await ctx.client.patch(url, headers=ctx.headers, json={"disabled": True})
    ok = resp.status_code in (200, 202)
    return ok, (
        f"Regra de firewall VPC '{fw_name}' desabilitada imediatamente."
        if ok
        else f"Falha HTTP {resp.status_code}: {resp.text[:300]}"
    )


async def _reapply_quota_cap(ctx: ActionContext) -> tuple[bool, str]:
    svc = ctx.params["service"]
    ov: dict[str, Any] = {
        "metric": ctx.params["metric"],
        "unit": ctx.params["unit"],
        "overrideValue": str(ctx.params["target_cap"]),
    }
    if ctx.params.get("dimensions"):
        ov["dimensions"] = ctx.params["dimensions"]
    q_headers = {**ctx.headers, "X-Goog-Request-Reason": "sentinel-circuit-breaker-auto-cap"}
    url = f"https://serviceusage.googleapis.com/v1beta1/projects/{ctx.project_number}/services/{svc}/consumerQuotaMetrics:importConsumerOverrides"
    resp = await ctx.client.post(
        url,
        headers=q_headers,
        json={"inlineSource": {"overrides": [ov]}, "force": True},
    )
    ok = resp.status_code == 200
    return ok, (
        f"Hard cap de cota reaplicado em {ctx.params['metric']} -> {ctx.params['target_cap']}."
        if ok
        else f"Falha HTTP {resp.status_code}: {resp.text[:300]}"
    )


async def _lock_snapshot_generation(ctx: ActionContext) -> tuple[bool, str]:
    auth_list = list(ctx.settings.get("authorized_snapshot_principals", []))
    return await enforce_snapshot_deny_policy(
        ctx.client, ctx.headers, ctx.project_id, ctx.project_number, auth_list
    )


async def _unlock_snapshot_generation(ctx: ActionContext) -> tuple[bool, str]:
    base = f"https://iam.googleapis.com/v2/policies/cloudresourcemanager.googleapis.com%2Fprojects%2F{ctx.project_id}/denypolicies"
    r_del = await ctx.client.delete(f"{base}/{SNAPSHOT_DENY_POLICY_ID}", headers=ctx.headers)
    ok = r_del.status_code in (200, 202, 404)
    return ok, (
        "Trava IAM v2 Deny Policy removida: geração manual de snapshots liberada."
        if ok
        else f"Falha DELETE DenyPolicy HTTP {r_del.status_code}: {r_del.text[:260]}"
    )


async def _delete_snapshot(ctx: ActionContext) -> tuple[bool, str]:
    snap_name = ctx.target.strip().split("/")[-1]
    s_url = f"https://compute.googleapis.com/compute/v1/projects/{ctx.project_id}/global/snapshots/{snap_name}"
    r_del = await ctx.client.delete(s_url, headers=ctx.headers)
    ok = r_del.status_code in (200, 202, 404)
    return ok, (
        f"Snapshot não autorizado '{snap_name}' abortado/excluído."
        if ok
        else f"Falha ao excluir snapshot '{snap_name}' (HTTP {r_del.status_code}): {r_del.text[:260]}"
    )


async def _block_unauthorized_snapshot(ctx: ActionContext) -> tuple[bool, str]:
    snap_name = ctx.target.strip().split("/")[-1]
    msgs: list[str] = []
    del_ok = True
    if snap_name and snap_name != "global-snapshots":
        del_ok, del_msg = await _delete_snapshot(ctx)
        msgs.append(f"Snapshot '{snap_name}' excluído" if del_ok else del_msg)
    lock_ok, lock_msg = await _lock_snapshot_generation(ctx)
    msgs.append(lock_msg)
    return del_ok and lock_ok, " | ".join(msgs)


async def _emergency_lockdown(ctx: ActionContext) -> tuple[bool, str]:
    targets = [
        "aiplatform.googleapis.com",
        "generativelanguage.googleapis.com",
        "cloudbuild.googleapis.com",
    ]
    results = []
    for svc in targets:
        url = f"https://serviceusage.googleapis.com/v1/projects/{ctx.project_id}/services/{svc}:disable"
        r = await ctx.client.post(
            url,
            headers=ctx.headers,
            json={"disableDependentServices": False, "checkIfServiceHasUsage": "SKIP"},
        )
        results.append(f"{svc}:HTTP_{r.status_code}")
    return True, f"LOCKDOWN GERAL acionado nas APIs de IA e Build ({', '.join(results)})."


ACTION_DISPATCH: dict[str, ActionHandler] = {
    "DISABLE_API": _disable_api,
    "ENABLE_API": _enable_api,
    "STOP_VM": _stop_vm,
    "START_VM": _start_vm,
    "CLOSE_BUCKET_PUBLIC": _close_bucket_public,
    "DELETE_SA_USER_KEYS": _delete_sa_user_keys,
    "DISABLE_SA_AND_KEYS": _disable_sa_and_keys,
    "STRIP_SA_ESCALATED_ROLES": _strip_sa_escalated_roles,
    "DISABLE_SERVICE_ACCOUNT": _disable_service_account,
    "ENABLE_SERVICE_ACCOUNT": _enable_service_account,
    "STRIP_CLOUDBUILD_ROLES": _strip_cloudbuild_roles,
    "DISABLE_FIREWALL_RULE": _disable_firewall_rule,
    "REAPPLY_QUOTA_CAP": _reapply_quota_cap,
    "LOCK_SNAPSHOT_GENERATION": _lock_snapshot_generation,
    "UNLOCK_SNAPSHOT_GENERATION": _unlock_snapshot_generation,
    "DELETE_SNAPSHOT": _delete_snapshot,
    "BLOCK_UNAUTHORIZED_SNAPSHOT": _block_unauthorized_snapshot,
    "EMERGENCY_LOCKDOWN": _emergency_lockdown,
}
