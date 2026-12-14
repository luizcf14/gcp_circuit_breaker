"""Coletor do Cloud Storage (PAP, Uniform Bucket-Level Access e exposição pública IAM)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from .gcp_client import get_json


async def collect_buckets(
    client: httpx.AsyncClient, headers: dict[str, str], project_id: str
) -> dict[str, Any]:
    """Coleta todos os buckets GCS, configurações PAP/UBLA e analisa vínculos públicos."""
    b_url = "https://storage.googleapis.com/storage/v1/b"
    st, data = await get_json(client, b_url, headers, params={"project": project_id})
    if st != 200 or not isinstance(data, dict):
        return {"total_buckets": 0, "public_buckets": 0, "public_write_buckets": 0, "buckets": []}

    items = data.get("items", [])

    async def _inspect_bucket(b: dict[str, Any]) -> dict[str, Any]:
        bname = b["name"]
        iam_cfg = b.get("iamConfiguration", {})
        pap = iam_cfg.get("publicAccessPrevention", "inherited")
        ubla = bool(iam_cfg.get("uniformBucketLevelAccess", {}).get("enabled", False))

        ist, iam_data = await get_json(
            client, f"https://storage.googleapis.com/storage/v1/b/{bname}/iam", headers
        )
        public_roles: list[str] = []
        public_write = False
        if ist == 200 and isinstance(iam_data, dict):
            for bind in iam_data.get("bindings", []):
                members = bind.get("members", [])
                if any(m in ("allUsers", "allAuthenticatedUsers") for m in members):
                    role = bind.get("role", "")
                    public_roles.append(role)
                    if any(w in role.lower() for w in ("creator", "admin", "writer", "owner", "editor")):
                        public_write = True

        return {
            "name": bname,
            "location": b.get("location", ""),
            "storage_class": b.get("storageClass", ""),
            "public_access_prevention": pap,
            "uniform_bucket_level_access": ubla,
            "is_public": len(public_roles) > 0,
            "public_write": public_write,
            "public_roles": public_roles,
            "created_at": b.get("timeCreated", ""),
        }

    buckets = list(await asyncio.gather(*[_inspect_bucket(b) for b in items]))
    buckets.sort(key=lambda x: (not x["public_write"], not x["is_public"], x["name"]))
    return {
        "total_buckets": len(buckets),
        "public_buckets": sum(1 for b in buckets if b["is_public"]),
        "public_write_buckets": sum(1 for b in buckets if b["public_write"]),
        "buckets": buckets,
    }
