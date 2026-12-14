"""Construção e aplicação de IAM v2 Deny Policies (bloqueio de geração não autorizada de Snapshots)."""

from __future__ import annotations

from typing import Any

import httpx

SNAPSHOT_DENY_POLICY_ID = "cb-deny-unauthorized-snapshots"


def build_snapshot_deny_policy_doc(
    project_number: str, authorized_principals: list[str], etag: str = ""
) -> dict[str, Any]:
    exceptions = [
        f"principal://iam.googleapis.com/projects/-/serviceAccounts/service-{project_number}@compute-system.iam.gserviceaccount.com"
    ]
    for raw in authorized_principals:
        principal = raw.strip()
        if not principal:
            continue
        if principal.startswith("principal://") or principal.startswith("principalSet://"):
            exceptions.append(principal)
        elif principal.endswith(".gserviceaccount.com"):
            exceptions.append(f"principal://iam.googleapis.com/projects/-/serviceAccounts/{principal}")
        else:
            exceptions.append(f"principal://goog/subject/{principal}")

    doc: dict[str, Any] = {
        "displayName": "GCP Circuit Breaker — Bloqueio de Snapshots Não Autorizados",
        "rules": [
            {
                "description": "Bloqueia criação manual não autorizada de snapshots de disco, preservando backups agendados oficiais do Compute Engine.",
                "denyRule": {
                    "deniedPrincipals": ["principalSet://goog/public:all"],
                    "exceptionPrincipals": sorted(set(exceptions)),
                    "deniedPermissions": [
                        "compute.googleapis.com/disks.createSnapshot",
                        "compute.googleapis.com/snapshots.create",
                    ],
                },
            }
        ],
    }
    if etag:
        doc["etag"] = etag
    return doc


async def enforce_snapshot_deny_policy(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    project_id: str,
    project_number: str,
    authorized_principals: list[str],
) -> tuple[bool, str]:
    base = f"https://iam.googleapis.com/v2/policies/cloudresourcemanager.googleapis.com%2Fprojects%2F{project_id}/denypolicies"
    r_get = await client.get(f"{base}/{SNAPSHOT_DENY_POLICY_ID}", headers=headers)
    if r_get.status_code == 200:
        etag = r_get.json().get("etag", "")
        doc = build_snapshot_deny_policy_doc(project_number, authorized_principals, etag=etag)
        r_put = await client.put(f"{base}/{SNAPSHOT_DENY_POLICY_ID}", headers=headers, json=doc)
        ok = r_put.status_code in (200, 202)
        return (
            ok,
            f"Trava IAM v2 Deny Policy ('{SNAPSHOT_DENY_POLICY_ID}') atualizada e ativa."
            if ok
            else f"Falha PUT DenyPolicy HTTP {r_put.status_code}: {r_put.text[:260]}",
        )

    doc = build_snapshot_deny_policy_doc(project_number, authorized_principals)
    r_post = await client.post(
        base, headers=headers, params={"policyId": SNAPSHOT_DENY_POLICY_ID}, json=doc
    )
    ok = r_post.status_code in (200, 202)
    return (
        ok,
        f"Trava IAM v2 Deny Policy ('{SNAPSHOT_DENY_POLICY_ID}') ativada: geração não autorizada de snapshots bloqueada."
        if ok
        else f"Falha POST DenyPolicy HTTP {r_post.status_code}: {r_post.text[:260]}",
    )
