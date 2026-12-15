"""Agendador assíncrono em background e estado de runtime dos ciclos de coleta e auditoria LLM."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from app.collectors import collect_full_posture
from app.llm import run_llm_registry_and_log_audit
from app.rules import evaluate_posture_and_trip
from app.storage import (
    get_latest_snapshot,
    get_settings,
    list_llm_audits,
    save_snapshot,
)

RUNTIME_STATE: dict[str, Any] = {
    "scan_in_progress": False,
    "llm_in_progress": False,
    "last_scan_ts": 0.0,
    "last_llm_ts": 0.0,
    "last_error": None,
}
_SCAN_LOCK = asyncio.Lock()
_LLM_LOCK = asyncio.Lock()


def _is_suspect_empty_posture(summary: dict[str, Any], prev_snapshot: dict[str, Any] | None) -> bool:
    if (
        summary.get("enabled_apis", 0) > 0
        or summary.get("total_vms", 0) > 0
        or summary.get("total_buckets", 0) > 0
    ):
        return False
    if not prev_snapshot:
        return False
    prev_sum = prev_snapshot.get("summary") or {}
    return bool(
        prev_sum.get("enabled_apis", 0) > 0
        or prev_sum.get("total_vms", 0) > 0
        or prev_sum.get("total_buckets", 0) > 0
    )


async def perform_scan_cycle() -> dict[str, Any]:
    async with _SCAN_LOCK:
        RUNTIME_STATE["scan_in_progress"] = True
        try:
            settings = get_settings()
            prev_snap = get_latest_snapshot()
            posture = await collect_full_posture(settings)
            if _is_suspect_empty_posture(posture["summary"], prev_snap):
                # Token OAuth expirado ou falha transitória de rede: força refresh do token e tenta novamente
                posture = await collect_full_posture(settings, force_refresh_token=True)
            if _is_suspect_empty_posture(posture["summary"], prev_snap):
                raise RuntimeError(
                    "Coleta GCP retornou zerada por falha transitória de rede ou token OAuth — preservando último snapshot válido."
                )

            snap_id = save_snapshot(posture["summary"], posture)
            triggered = await evaluate_posture_and_trip(posture, settings)
            RUNTIME_STATE["last_scan_ts"] = time.time()
            RUNTIME_STATE["last_error"] = None
            return {
                "snapshot_id": snap_id,
                "summary": posture["summary"],
                "triggered_alerts": triggered,
            }
        except Exception as exc:
            RUNTIME_STATE["last_error"] = str(exc)
            raise
        finally:
            RUNTIME_STATE["scan_in_progress"] = False


async def perform_llm_cycle() -> dict[str, Any]:
    async with _LLM_LOCK:
        RUNTIME_STATE["llm_in_progress"] = True
        try:
            settings = get_settings()
            latest = get_latest_snapshot()
            if latest:
                posture = latest["payload"]
            else:
                posture = await collect_full_posture(settings)
                save_snapshot(posture["summary"], posture)
            res = await run_llm_registry_and_log_audit(posture, settings)
            RUNTIME_STATE["last_llm_ts"] = time.time()
            return res
        finally:
            RUNTIME_STATE["llm_in_progress"] = False


async def run_background_scheduler(stop_event: asyncio.Event) -> None:
    """Executa ciclos periódicos de coleta GCP e auditoria Gemma 4 em background."""
    if list_llm_audits(limit=1):
        RUNTIME_STATE["last_llm_ts"] = time.time()

    await asyncio.sleep(1.0)
    try:
        await perform_scan_cycle()
    except Exception:
        pass

    while not stop_event.is_set():
        await asyncio.sleep(5.0)
        settings = get_settings()
        now = time.time()

        poll_sec = max(30, int(settings.get("poll_interval_seconds", 120)))
        if now - RUNTIME_STATE["last_scan_ts"] >= poll_sec and not RUNTIME_STATE["scan_in_progress"]:
            try:
                await perform_scan_cycle()
            except Exception:
                pass

        if settings.get("llm_enabled", True) and not RUNTIME_STATE["llm_in_progress"]:
            llm_sec = max(60, int(settings.get("llm_interval_minutes", 15)) * 60)
            if RUNTIME_STATE["last_llm_ts"] > 0 and (now - RUNTIME_STATE["last_llm_ts"] >= llm_sec):
                try:
                    await perform_llm_cycle()
                except Exception:
                    pass
            elif RUNTIME_STATE["last_llm_ts"] == 0 and RUNTIME_STATE["last_scan_ts"] > 0:
                RUNTIME_STATE["last_llm_ts"] = now
                asyncio.create_task(perform_llm_cycle())
