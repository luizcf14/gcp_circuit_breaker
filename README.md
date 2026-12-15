# GCP Circuit Breaker

Aplicação local de **Monitoramento Contínuo, Detecção de Intrusão (Anti-LLM-Jacking) e Disjuntor Automático (*Circuit Breaker*)** para projetos **Google Cloud Platform (GCP)**, com auditoria periódica e chat interativo sobre o **Artifact Registry** e **Cloud Audit Logs** via **Gemma 4 rodando localmente no Ollama**.

---

## Principais Recursos

- **Quadro de Disjuntores Estilo Sala de Controle (ISA-101):** seccionamento e rearme bidirecional em 1 clique para **APIs Críticas** (Vertex AI, Gemini API, Cloud Build, Compute, Cloud Run, Storage, BigQuery, Secret Manager), **Máquinas Virtuais** e **Relés Automáticos**.
- **Assistente Guiado de Criação de Relés (Wizard de 4 Passos):** crie ou ajuste regras de proteção passo a passo (modelos prontos, seleção visual de APIs/portas/limites e resumo em linguagem natural) sem precisar escrever JSON manualmente, além de importação em 1 clique da baseline atual do seu projeto GCP.
- **Trava Anti-Clonagem de Discos (`CB-SNAP-00`):** gera alerta imediato (`WARNING`), exclui snapshots manuais não autorizados e aplica **Google Cloud IAM v2 Deny Policy** (`compute.disks.createSnapshot`) preservando agendas oficiais de backup.
- **Vigilância Universal de Escalada Repentina de Roles IAM:** monitora todas as chaves e Service Accounts do projeto — escaladas repentinas para roles **`ADMIN` / `Owner` / `Editor`** desativam automaticamente a chave e a Service Account; outras roles críticas fora da baseline disparam alerta imediato.
- **Inspetor Forense Linha a Linha (`L01..LN`):** ao clicar em qualquer alerta, exibe o endpoint GCP exato da coleta, o payload JSON bruto com destaque na linha da evidência e os `Cloud Audit Logs` correlacionados ao vivo.
- **Auditor & Chat em Streaming com Gemma 4 Local (Ollama):** avalia periodicamente o Artifact Registry e os logs administrativos sem enviar dados para APIs externas e permite conversar com o modelo sobre qualquer evento da trilha de auditoria.
- **Notificações Automáticas por E-mail (SMTP/TLS), Webhook & Alarme Sonoro por Gravidade:** dispara alertas formatados em HTML + texto puro sempre que um **alerta é acionado**, quando qualquer **disjuntor é acionado (OFF / bloqueio)** e quando um **disjuntor é desacionado / religado (ON)** — além de emitir **alarmes sonoros distintos por severidade (`CRITICAL`, `WARNING` e `LOW`)** via Web Audio API com silenciamento em 1 clique (`Som: ON / OFF`).
- **Zero Chaves Estáticas:** opera fora do plano de controle da nuvem reutilizando o token OAuth2 efêmero da sessão local do `gcloud` CLI.

---

## 1. Como Rodar Localmente

### Pré-requisitos
- Python 3.11+ (`pip install -r requirements.txt`)
- Google Cloud SDK (`gcloud auth login`)
- [Ollama](https://ollama.com/) rodando localmente (`ollama serve` + `ollama pull gemma4:24b` ou variante local `gemma4`)

### Configuração da Baseline Local (Opcional)
Copie `config.example.json` para `config.local.json` (ignorado pelo Git) para definir suas baselines locais de VMs, buckets públicos permitidos, agendas de snapshot e administradores confiáveis — ou deixe que a aplicação detecte automaticamente o projeto ativo do `gcloud` CLI:
```powershell
Copy-Item config.example.json config.local.json
```

### Iniciar ou Parar o Disjuntor
```powershell
.\start.ps1
```
- **Painel Web:** `http://127.0.0.1:8787`
- **Parar o serviço:** pressione `Ctrl + C` no terminal ou execute `.\stop.ps1`.

---

## 2. Arquitetura Modular (`app/`)

```text
gcp-circuit-breaker/
├── main.py                      # Entrypoint enxuto (inicializa DB e sobe uvicorn)
├── config.example.json          # Modelo de configuração local de baselines
├── start.ps1 / stop.ps1         # Scripts de inicialização e parada (porta 8787)
├── requirements.txt
├── static/                      # Interface Web (index.html, styles.css, app.js)
└── app/
    ├── server.py                # Fábrica FastAPI (create_app), lifespan e middlewares
    ├── scheduler.py             # Loops assíncronos de coleta GCP e auditoria Gemma 4
    ├── core/
    │   ├── settings.py          # Diretórios, detecção gcloud e baselines configuráveis
    │   └── default_rules.py     # Catálogo inicial dos relés determinísticos
    ├── storage/
    │   ├── connection.py        # Conexão SQLite thread-safe, schema e migrações
    │   ├── settings_repo.py     # CRUD de configurações e regras
    │   ├── telemetry_repo.py    # Histórico de snapshots de postura GCP
    │   ├── alerts_repo.py       # Alertas deduplicados e eventos do disjuntor
    │   └── llm_repo.py          # Pareceres estruturados e chat do Gemma 4
    ├── collectors/
    │   ├── gcp_client.py        # Cache de token OAuth gcloud CLI e wrappers HTTP
    │   ├── apis.py              # Service Usage API + Cloud Monitoring TimeSeries
    │   ├── compute.py           # Compute Engine VMs, Firewall VPC, Snapshots e Deny Policies
    │   ├── storage_gcs.py       # Cloud Storage (PAP, UBLA e exposição pública)
    │   ├── quotas_iam.py        # Hard Caps de Cota, Service Accounts, Roles IAM e API Keys
    │   ├── registry_logs.py     # Artifact Registry (imagens Docker) e Cloud Audit Logs
    │   └── forensics.py         # Formatação numerada por linha (L01..LN) e busca de logs por alerta
    ├── rules/
    │   ├── evaluators.py        # Avaliadores puros por tipo de regra (Registry Pattern)
    │   └── provenance.py        # Metadados padronizados de proveniência forense
    ├── breaker/
    │   ├── actions.py           # Handlers isolados de contenção/rearme (Dispatch Table)
    │   ├── deny_policies.py     # Políticas IAM v2 Deny para bloqueio de snapshots
    │   └── notifications.py     # Envio de alertas via Webhook (Slack/Discord/Chat)
    ├── llm/
    │   ├── schemas.py           # Modelos Pydantic e construtores de system prompts
    │   ├── ollama_client.py     # Healthcheck Ollama, resolução de modelo Gemma 4 e extração JSON
    │   ├── auditor.py           # Auditoria periódica estruturada com score de risco (0–100)
    │   └── chat.py              # Chat conversacional em streaming (NDJSON) sobre os logs
    └── api/
        ├── schemas.py           # Payloads Pydantic das rotas HTTP
        ├── routes_ui.py         # Servimento da interface estática
        ├── routes_dashboard.py  # Telemetria, regras, evidências forenses e acionamento manual
        └── routes_llm.py        # Rotas do Gemma 4 / Ollama (status, auditoria e chat stream)
```
