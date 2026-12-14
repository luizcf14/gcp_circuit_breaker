"""Schemas Pydantic de entrada para as rotas HTTP da API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ManualTripRequest(BaseModel):
    action: str
    target_resource: str
    extra_params: dict[str, Any] = {}


class RulePayload(BaseModel):
    id: str
    name: str
    description: str = ""
    category: str
    rule_type: str
    params: dict[str, Any] = {}
    severity: str = "HIGH"
    action: str = "ALERT_ONLY"
    enabled: bool = True


class AckPayload(BaseModel):
    alert_id: int | None = None


class ChatRequest(BaseModel):
    message: str
