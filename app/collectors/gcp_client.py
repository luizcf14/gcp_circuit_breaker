"""Cliente HTTP assíncrono e gerenciamento de token OAuth2 efêmero via gcloud CLI."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from typing import Any

import httpx

_TOKEN_CACHE: dict[str, Any] = {"token": "", "expires_at": 0.0}


def get_gcloud_access_token(force_refresh: bool = False) -> str:
    """Obtém OAuth2 access token da sessão local do gcloud CLI com cache curto (5 min) e auto-refresh."""
    now = time.time()
    if not force_refresh and _TOKEN_CACHE["token"] and now < _TOKEN_CACHE["expires_at"]:
        return str(_TOKEN_CACHE["token"])

    gcloud_bin = shutil.which("gcloud.cmd") or shutil.which("gcloud")
    if not gcloud_bin:
        raise RuntimeError("Binário 'gcloud' não encontrado no PATH desta máquina.")

    res = subprocess.run(
        [gcloud_bin, "auth", "print-access-token", "--quiet"],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    token = res.stdout.strip()
    if not token:
        raise RuntimeError("gcloud auth print-access-token retornou vazio. Execute 'gcloud auth login'.")

    _TOKEN_CACHE["token"] = token
    # Cache curto (300s) porque o token retornado pelo gcloud já pode estar próximo da expiração de 60 min
    _TOKEN_CACHE["expires_at"] = now + 300
    return token


def build_gcp_headers(token: str, project_id: str, json_content: bool = False) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Goog-User-Project": project_id,
        "Accept": "application/json",
    }
    if json_content:
        headers["Content-Type"] = "application/json"
    return headers


async def get_json(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    params: Any = None,
) -> tuple[int, Any]:
    for attempt in range(2):
        try:
            resp = await client.get(url, headers=headers, params=params)
            if resp.status_code == 200:
                return 200, resp.json()
            if resp.status_code == 401 and attempt == 0:
                fresh = await asyncio.to_thread(get_gcloud_access_token, True)
                headers["Authorization"] = f"Bearer {fresh}"
                continue
            return resp.status_code, resp.text[:500]
        except Exception as exc:
            if attempt == 0:
                await asyncio.sleep(0.4)
                continue
            return 0, str(exc)
    return 0, "unreachable"


async def post_json(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
) -> tuple[int, Any]:
    for attempt in range(2):
        try:
            resp = await client.post(url, headers=headers, json=body)
            if resp.status_code == 200:
                return 200, resp.json()
            if resp.status_code == 401 and attempt == 0:
                fresh = await asyncio.to_thread(get_gcloud_access_token, True)
                headers["Authorization"] = f"Bearer {fresh}"
                continue
            return resp.status_code, resp.text[:500]
        except Exception as exc:
            if attempt == 0:
                await asyncio.sleep(0.4)
                continue
            return 0, str(exc)
    return 0, "unreachable"
