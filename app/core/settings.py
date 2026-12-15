"""Diretórios do projeto e configurações/baselines padrão do GCP Circuit Breaker."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

# Raiz do projeto (gcp-circuit-breaker/)
BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "sentinel.db"
STATIC_DIR = BASE_DIR / "static"
LOCAL_CONFIG_PATH = BASE_DIR / "config.local.json"


def _detect_gcloud_project() -> tuple[str, str]:
    """Detecta automaticamente project_id e project_number da sessão ativa do gcloud CLI caso não configurados."""
    proj_id = os.environ.get("GCP_PROJECT_ID", "").strip()
    proj_num = os.environ.get("GCP_PROJECT_NUMBER", "").strip()
    gcloud_bin = shutil.which("gcloud.cmd") or shutil.which("gcloud")
    if not gcloud_bin:
        return proj_id or "my-gcp-project", proj_num or "000000000000"

    if not proj_id:
        try:
            res = subprocess.run(
                [gcloud_bin, "config", "get-value", "project", "--quiet"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            val = res.stdout.strip()
            if res.returncode == 0 and val and val != "(unset)":
                proj_id = val
        except Exception:
            pass

    if proj_id and not proj_num:
        try:
            res = subprocess.run(
                [gcloud_bin, "projects", "describe", proj_id, "--format=value(projectNumber)", "--quiet"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            val = res.stdout.strip()
            if res.returncode == 0 and val.isdigit():
                proj_num = val
        except Exception:
            pass

    return proj_id or "my-gcp-project", proj_num or "000000000000"


def _load_default_settings() -> dict[str, Any]:
    local_overrides: dict[str, Any] = {}
    if LOCAL_CONFIG_PATH.exists():
        try:
            local_overrides = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            local_overrides = {}

    proj_id = str(os.environ.get("GCP_PROJECT_ID") or local_overrides.get("project_id") or "").strip()
    proj_num = str(os.environ.get("GCP_PROJECT_NUMBER") or local_overrides.get("project_number") or "").strip()
    if not proj_id or not proj_num:
        det_id, det_num = _detect_gcloud_project()
        proj_id = proj_id or det_id
        proj_num = proj_num or det_num

    base: dict[str, Any] = {
        "project_id": proj_id,
        "project_number": proj_num,
        # Inicia em DRY_RUN (Simulação/Alerta) por segurança até o operador armar na UI
        "breaker_mode": "DRY_RUN",  # "DRY_RUN" | "ARMED"
        "poll_interval_seconds": 120,
        "llm_enabled": True,
        "llm_provider": "ollama",
        "ollama_base_url": os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        "llm_interval_minutes": 15,
        "llm_model": os.environ.get("OLLAMA_MODEL", "gemma4:24b"),
        "llm_auto_trip_score": 85,
        "webhook_url": os.environ.get("ALERT_WEBHOOK_URL", ""),
        # Notificações por E-mail (SMTP) para alertas, acionamento e desacionamento de disjuntores
        "email_enabled": bool(os.environ.get("SMTP_HOST") and os.environ.get("ALERT_EMAIL_TO")),
        "smtp_host": os.environ.get("SMTP_HOST", "smtp.gmail.com"),
        "smtp_port": int(os.environ.get("SMTP_PORT", "587") or 587),
        "smtp_use_tls": os.environ.get("SMTP_USE_TLS", "true").lower() not in ("0", "false", "no"),
        "smtp_username": os.environ.get("SMTP_USERNAME", ""),
        "smtp_password": os.environ.get("SMTP_PASSWORD", ""),
        "smtp_from": os.environ.get("SMTP_FROM", ""),
        "email_recipients": [
            e.strip() for e in os.environ.get("ALERT_EMAIL_TO", "").split(",") if e.strip()
        ],
        "email_on_alert": True,
        "email_on_breaker_trip": True,
        "email_on_breaker_untrip": True,
        # Alerta sonoro no painel Web diferenciado por gravidade (CRITICAL/HIGH vs WARNING/MEDIUM vs LOW)
        "sound_enabled": True,
        "sound_min_severity": "WARNING",  # "CRITICAL" | "WARNING" | "ALL"
        "sound_volume": 70,
        "trusted_admin_emails": [],
        "allowed_running_vms": [],
        "allowed_known_vms": [],
        "allowed_public_read_buckets": [],
        "forbidden_enabled_apis": [
            "cloudbuild.googleapis.com",
        ],
        "allowed_registry_locations": [
            "us-central1",
            "us-east1",
            "southamerica-east1",
            "europe-west1",
            "us",
            "europe",
        ],
        "allowed_snapshot_schedules": [
            "default-schedule-1",
        ],
        "allowed_known_snapshots": [],
        "authorized_snapshot_principals": [],
        "allowed_sa_roles_baseline": {
            f"{proj_num}@cloudbuild.gserviceaccount.com": [
                "roles/cloudbuild.builds.builder",
            ],
        },
    }
    for key, val in local_overrides.items():
        if key in base and key not in ("project_id", "project_number"):
            base[key] = val
    return base


DEFAULT_SETTINGS: dict[str, Any] = _load_default_settings()
