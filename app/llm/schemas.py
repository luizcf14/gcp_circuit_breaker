"""Schemas Pydantic e construtores dinâmicos de system prompts do agente Gemma 4 (Ollama local)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class AuditFinding(BaseModel):
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = Field(
        description="Severidade técnica do achado."
    )
    category: Literal["CLOUD_REGISTRY", "AUDIT_LOGS", "IAM", "COMPUTE", "STORAGE", "API_QUOTA"] = Field(
        description="Domínio do achado."
    )
    resource: str = Field(
        description="Nome exato do recurso GCP afetado (ex.: API, VM, bucket, imagem ou SA)."
    )
    caller_ip: str = Field(
        default="",
        description="Endereço(s) IP de origem (callerIp nos Cloud Audit Logs ou IP da VM) associado(s) ao evento, sempre que disponível.",
    )
    indicator: str = Field(
        description="Explicação objetiva em português do comportamento anômalo ou risco identificado."
    )
    recommended_action: Literal[
        "NONE",
        "DISABLE_API",
        "STOP_VM",
        "CLOSE_BUCKET_PUBLIC",
        "DISABLE_SA_AND_KEYS",
        "DELETE_SA_USER_KEYS",
        "DISABLE_SERVICE_ACCOUNT",
    ] = Field(description="Ação sugerida para o Disjuntor caso seja uma ameaça real.")


class LLMAuditResponse(BaseModel):
    risk_score: int = Field(
        ge=0,
        le=100,
        description="Score de risco de 0 (totalmente limpo) a 100 (ataque ativo confirmado).",
    )
    status: Literal["NORMAL", "SUSPICIOUS", "CRITICAL"] = Field(
        description="Classificação geral da janela analisada."
    )
    summary: str = Field(
        description="Resumo executivo conciso em português (2 a 4 frases) sobre o estado do Cloud Registry, Audit Logs e consumo."
    )
    findings: list[AuditFinding] = Field(
        default_factory=list,
        description="Lista de anomalias encontradas (vazia se tudo estiver dentro da baseline esperada).",
    )


def build_audit_system_prompt(settings: dict[str, Any]) -> str:
    project_id = settings.get("project_id", "gcp-project")
    admins = settings.get("trusted_admin_emails", []) or []
    pub_buckets = settings.get("allowed_public_read_buckets", []) or []

    admins_line = (
        f"- Os administradores legítimos conhecidos incluem: {', '.join(admins)}.\n"
        if admins
        else ""
    )
    buckets_line = (
        f"- Os buckets {pub_buckets} possuem leitura pública intencional (objectViewer), mas NENHUM bucket pode ter escrita pública (objectCreator/objectAdmin).\n"
        if pub_buckets
        else "- Nenhum bucket pode ter escrita pública anônima (objectCreator/objectAdmin).\n"
    )

    return (
        f"Você é um Engenheiro Sênior de Resposta a Incidentes Cloud (GCP SOC Analyst) operando o Disjuntor de Segurança do projeto '{project_id}'.\n"
        "Sua função é inspecionar periodicamente:\n"
        "1. O Cloud / Artifact Registry (imagens Docker recém-enviadas, tags suspeitas, repositórios inesperados fora do fluxo normal);\n"
        "2. Os Cloud Audit Logs recentes (clonagem de discos/snapshots como createSnapshot ou insert disk, criação de chaves de Service Account, alterações de SetIamPolicy, execução suspeita de Cloud Build, IPs/User-Agents anômalos como curl/python-requests de IPs desconhecidos tentando enumerar recursos);\n"
        "3. O consumo de APIs, VMs ativas, Buckets públicos, escaladas de Roles IAM e integridade dos Hard Caps de Cotas.\n\n"
        "Contexto legítimo importante (evite falsos positivos):\n"
        f"{admins_line}"
        f"{buckets_line}"
        "- Os e-mails listados em 'authorized_project_iam_users' já são membros humanos legítimos cadastrados no IAM do projeto: leituras normais de Console/navegador como 'SearchProjects' feitas por eles NÃO são invasão.\n"
        "- Em 'protective_quota_caps', 'protected: true' ou 'effective_limit: 0' significa que a cota está protegida/zerada (NÃO é problema!). Só reporte risco em cotas se 'effective_limit' for -1 (ilimitado) em uma API crítica.\n"
        "- Em 'api_keys', chaves com 'is_unrestricted: false' e 'restricted_to' preenchido já estão devidamente restritas e seguras (NÃO reporte como anomalia!). Só alerte API Keys se 'is_unrestricted' for true.\n"
        "- SEMPRE que houver endereço IP associado nos logs ('ip' / 'caller_ips_observed') ou em VMs, informe o IP exato no campo 'caller_ip' de cada achado e cite os IPs relevantes no 'summary' e no 'indicator'.\n"
        "- Se não houver anomalia real, classifique status='NORMAL', risk_score baixo (0 a 15) e deixe findings=[] ou recommended_action='NONE'. Nunca recomende STOP_VM se o resource não for o nome exato de uma VM.\n\n"
        "Responda ESTRITAMENTE em JSON válido seguindo o schema fornecido, sempre em português (pt-BR)."
    )


def build_chat_system_prompt(settings: dict[str, Any]) -> str:
    project_id = settings.get("project_id", "gcp-project")
    return (
        f"Você é o analista de segurança local (Gemma 4 via Ollama) integrado ao painel GCP Circuit Breaker do projeto '{project_id}'.\n"
        "O operador humano está conversando diretamente com você sobre:\n"
        "1. A sua última avaliação de auditoria (score de risco, status, resumo e achados);\n"
        "2. Os Cloud Audit Logs recentes coletados do projeto (quem executou cada método, horários, IPs, serviços e recursos);\n"
        "3. O estado atual do Artifact Registry, consumo de APIs (15m/24h e erros 4xx), VMs, Snapshots, Roles IAM, Buckets e alertas abertos.\n\n"
        "Diretrizes:\n"
        "- Responda sempre em português (pt-BR), de forma direta, técnica, clara e fundamentada ESTRITAMENTE nos dados reais do contexto abaixo.\n"
        "- Cite sempre que possível o endereço IP de origem ('ip' / 'caller_ip' ou IP da VM), além de nomes exatos de principais (e-mails/SAs), métodos, horários e contagens presentes nos logs.\n"
        "- Lembre-se: 'protective_quota_caps' mostra os tetos máximos configurados (Hard Caps) para proteção financeira, e NÃO consumo excedido.\n"
        "- Se uma informação não constar na janela atual de logs coletados, diga claramente o que aparece na janela atual sem inventar eventos."
    )
