let STATE = null;
let _PENDING_MODAL_ACTION = null;
let _EMERGENCY_PREVIEW = false;
let _CHAT_BUSY = false;
let _AUDIO_CTX = null;
let _ANNOUNCED_ALERT_IDS = new Set();
let _ANNOUNCED_LLM_AUDIT_ID = null;
let _AUDIO_TRACKER_INITIALIZED = false;
let _PENDING_UNLOCK_SOUND_SEV = null;

function _loadLocalSoundPrefs() {
  try {
    const raw = localStorage.getItem("cb_sound_prefs");
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function _saveLocalSoundPrefs(prefs) {
  try {
    const merged = { ..._loadLocalSoundPrefs(), ...prefs };
    localStorage.setItem("cb_sound_prefs", JSON.stringify(merged));
  } catch {
    // ignore storage errors
  }
}

function _effectiveSoundSettings(settings = {}) {
  const local = _loadLocalSoundPrefs();
  const enabled =
    typeof settings.sound_enabled === "boolean"
      ? settings.sound_enabled
      : typeof local.sound_enabled === "boolean"
      ? local.sound_enabled
      : true;
  const minSev = settings.sound_min_severity || local.sound_min_severity || "WARNING";
  const vol = Number(settings.sound_volume ?? local.sound_volume ?? 70) || 70;
  return {
    sound_enabled: enabled,
    sound_min_severity: minSev,
    sound_volume: Math.min(100, Math.max(10, vol)),
  };
}

function _getAudioCtx() {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return null;
  if (!_AUDIO_CTX || _AUDIO_CTX.state === "closed") {
    _AUDIO_CTX = new Ctx();
  }
  return _AUDIO_CTX;
}

function _severityRank(sev) {
  const s = String(sev || "").toUpperCase();
  if (s === "CRITICAL") return 4;
  if (s === "HIGH") return 3;
  if (s === "WARNING" || s === "MEDIUM" || s === "SUSPICIOUS") return 2;
  if (s === "LOW") return 1;
  return 0;
}

function _meetsMinSoundSeverity(sev, minSetting = "WARNING") {
  const rank = _severityRank(sev);
  if (rank <= 0) return false;
  const m = String(minSetting || "WARNING").toUpperCase();
  if (m === "CRITICAL") return rank >= 3; // CRITICAL ou HIGH
  if (m === "ALL") return rank >= 1; // LOW, MEDIUM, WARNING, HIGH, CRITICAL
  return rank >= 2; // Padrão WARNING: WARNING/MEDIUM + HIGH/CRITICAL
}

function _scheduleNote(ctx, freq, startOffset, duration, peakGain, waveType = "triangle") {
  const now = ctx.currentTime + startOffset;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = waveType;
  osc.frequency.setValueAtTime(freq, now);

  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.linearRampToValueAtTime(peakGain, now + 0.014);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);

  osc.connect(gain);
  gain.connect(ctx.destination);
  osc.start(now);
  osc.stop(now + duration + 0.02);
}

async function playSeverityAlertSound(severity, { forceTest = false } = {}) {
  const snd = _effectiveSoundSettings(STATE?.settings || {});
  if (!forceTest && !snd.sound_enabled) return;

  const ctx = _getAudioCtx();
  if (!ctx) return;

  if (ctx.state === "suspended") {
    try {
      await ctx.resume();
    } catch {
      _PENDING_UNLOCK_SOUND_SEV = severity;
      return;
    }
    if (ctx.state === "suspended") {
      _PENDING_UNLOCK_SOUND_SEV = severity;
      return;
    }
  }

  const masterVol = (snd.sound_volume / 100) * 0.28;
  const rank = _severityRank(severity);

  if (rank >= 3) {
    // CRITICAL / HIGH: Alarme industrial urgente de dupla rajada (880Hz -> 659Hz -> 988Hz x2)
    const seq = [
      [880.0, 0.0, 0.13],
      [659.25, 0.14, 0.13],
      [987.77, 0.28, 0.18],
      [880.0, 0.60, 0.13],
      [659.25, 0.74, 0.13],
      [987.77, 0.88, 0.22],
    ];
    for (const [f, off, dur] of seq) {
      _scheduleNote(ctx, f, off, dur, masterVol, "sawtooth");
      _scheduleNote(ctx, f * 0.5, off, dur, masterVol * 0.45, "triangle");
    }
  } else if (rank === 2) {
    // WARNING / MEDIUM: Duplo chime âmbar de atenção operacional (C5 -> E5)
    _scheduleNote(ctx, 523.25, 0.0, 0.19, masterVol * 0.85, "triangle");
    _scheduleNote(ctx, 659.25, 0.21, 0.28, masterVol * 0.85, "triangle");
  } else {
    // LOW: Notificação curta e discreta (A4 suave)
    _scheduleNote(ctx, 440.0, 0.0, 0.18, masterVol * 0.6, "sine");
  }
}

function previewAlertSound(severity) {
  const volInput = document.getElementById("cfgSoundVolume");
  if (volInput && STATE?.settings) {
    STATE.settings.sound_volume = Number(volInput.value) || 70;
  }
  playSeverityAlertSound(severity, { forceTest: true });
}

function renderSoundToggleBtn(settings = {}) {
  const btn = document.getElementById("btnSoundToggle");
  if (!btn) return;
  const { sound_enabled } = _effectiveSoundSettings(settings);
  const iconOn = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><path d="M15.54 8.46a5 5 0 0 1 0 7.07"></path><path d="M19.07 4.93a10 10 0 0 1 0 14.14"></path></svg>`;
  const iconOff = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><line x1="23" y1="9" x2="17" y2="15"></line><line x1="17" y1="9" x2="23" y2="15"></line></svg>`;
  btn.innerHTML = `${sound_enabled ? iconOn : iconOff} <span>${sound_enabled ? "Som: ON" : "Som: OFF"}</span>`;
  btn.style.borderColor = sound_enabled ? "var(--ok-border)" : "var(--border-strong)";
  btn.style.opacity = sound_enabled ? "1" : "0.75";
}

async function toggleSoundQuick() {
  const cur = _effectiveSoundSettings(STATE?.settings || {});
  const next = !cur.sound_enabled;
  _saveLocalSoundPrefs({ sound_enabled: next });
  if (STATE?.settings) {
    STATE.settings.sound_enabled = next;
  }
  const chk = document.getElementById("cfgSoundEnabled");
  if (chk) chk.checked = next;

  if (!next && _AUDIO_CTX && _AUDIO_CTX.state !== "closed") {
    try {
      await _AUDIO_CTX.close();
    } catch {
      // ignore
    }
    _AUDIO_CTX = null;
    _PENDING_UNLOCK_SOUND_SEV = null;
  }

  renderSoundToggleBtn(STATE?.settings || { sound_enabled: next });
  try {
    await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({ sound_enabled: next }),
    });
  } catch {
    // localStorage fallback already saved if older backend process hasn't restarted yet
  }

  if (next) {
    playSeverityAlertSound("LOW", { forceTest: true });
    showToast("Alerta sonoro ativado.");
  } else {
    showToast("Alerta sonoro desativado (mudo).");
  }
}

function _evaluateAndTriggerAudioAlerts(openAlerts, latestLlm, settings) {
  const snd = _effectiveSoundSettings(settings);
  let highestNewSeverity = null;
  const consider = (sev) => {
    if (_meetsMinSoundSeverity(sev, snd.sound_min_severity)) {
      if (!highestNewSeverity || _severityRank(sev) > _severityRank(highestNewSeverity)) {
        highestNewSeverity = sev;
      }
    }
  };

  for (const a of openAlerts || []) {
    if (!_ANNOUNCED_ALERT_IDS.has(a.id)) {
      _ANNOUNCED_ALERT_IDS.add(a.id);
      consider(a.severity);
    }
  }

  if (latestLlm && latestLlm.id) {
    if (!_AUDIO_TRACKER_INITIALIZED) {
      // Na primeira abertura da página, não repete som de auditorias antigas do Gemma 4 já salvas
      _ANNOUNCED_LLM_AUDIT_ID = latestLlm.id;
    } else if (_ANNOUNCED_LLM_AUDIT_ID !== latestLlm.id) {
      _ANNOUNCED_LLM_AUDIT_ID = latestLlm.id;
      if (latestLlm.status === "CRITICAL") {
        consider("CRITICAL");
      } else if (latestLlm.status === "SUSPICIOUS") {
        consider("WARNING");
      } else if (Array.isArray(latestLlm.findings) && latestLlm.findings.length > 0) {
        for (const f of latestLlm.findings) consider(f.severity);
      }
    }
  }

  _AUDIO_TRACKER_INITIALIZED = true;

  if (highestNewSeverity && snd.sound_enabled) {
    playSeverityAlertSound(highestNewSeverity);
  }
}

// Desbloqueia Web Audio no primeiro clique/tecla do operador caso houvesse alarme ativo ao abrir a página
["pointerdown", "keydown"].forEach((evtName) => {
  window.addEventListener(
    evtName,
    () => {
      if (_PENDING_UNLOCK_SOUND_SEV) {
        const sev = _PENDING_UNLOCK_SOUND_SEV;
        _PENDING_UNLOCK_SOUND_SEV = null;
        playSeverityAlertSound(sev);
      }
    },
    { passive: true }
  );
});

(function initSavedTheme() {
  const saved = localStorage.getItem("gemma4_cb_theme");
  if (saved === "light") {
    document.documentElement.setAttribute("data-theme", "light");
  }
})();

function toggleContrastTheme() {
  const isLight = document.documentElement.getAttribute("data-theme") === "light";
  if (isLight) {
    document.documentElement.removeAttribute("data-theme");
    localStorage.setItem("gemma4_cb_theme", "dark");
  } else {
    document.documentElement.setAttribute("data-theme", "light");
    localStorage.setItem("gemma4_cb_theme", "light");
  }
}

function toggleEmergencyPreview() {
  _EMERGENCY_PREVIEW = !_EMERGENCY_PREVIEW;
  const btn = document.getElementById("btnSimEmergency");
  if (btn) {
    btn.className = _EMERGENCY_PREVIEW ? "btn btn-sm btn-emergency" : "btn btn-sm";
    btn.textContent = _EMERGENCY_PREVIEW ? "Encerrar Teste de Emergência" : "Testar Visual de Emergência";
  }
  if (_EMERGENCY_PREVIEW) {
    playSeverityAlertSound("CRITICAL");
  }
  renderAll();
}

const API_BASE =
  window.location.protocol === "file:" || (window.location.port && window.location.port !== "8787")
    ? "http://127.0.0.1:8787"
    : "";

// Biblioteca de Ícones Vetoriais Técnicos por Tipo de Disjuntor
const BREAKER_ICONS = {
  // Família API: IA / Modelos Generativos
  api_ai: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9L12 3z"/><path d="M5 3v4"/><path d="M3 5h4"/><path d="M19 17v4"/><path d="M17 19h4"/></svg>`,
  // Família API: CI/CD & Cloud Build
  api_build: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="6" r="3"/><circle cx="18" cy="18" r="3"/><path d="M8.6 7.5L15.4 16.5"/><circle cx="18" cy="6" r="3"/><path d="M15 6H9"/></svg>`,
  // Família API: Geoespacial, Satélite & Mapas
  api_geo: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8"/><path d="M3.6 15h16.8"/><path d="M12 3a14.5 14.5 0 0 0 0 18"/><path d="M12 3a14.5 14.5 0 0 1 0 18"/></svg>`,
  // Família API: Dados & BigQuery
  api_data: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5"/><path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3"/></svg>`,
  // Família API: Containers / Cloud Run
  api_container: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.3 7 12 12 20.7 7"/><line x1="12" y1="22" x2="12" y2="12"/></svg>`,
  // Família API: Conector de Endpoint Padrão
  api_plug: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/></svg>`,
  // Família Hardware VM: Chassi Rack / Blade Server (Diferente de API!)
  vm_server: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="7" rx="1.5"/><rect x="2" y="14" width="20" height="7" rx="1.5"/><line x1="6" y1="6.5" x2="6.01" y2="6.5"/><line x1="6" y1="17.5" x2="6.01" y2="17.5"/><line x1="10" y1="6.5" x2="18" y2="6.5"/><line x1="10" y1="17.5" x2="18" y2="17.5"/></svg>`,
  // Família Hardware VM com GPU: Processador / Chip
  vm_gpu: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="2" x2="9" y2="5"/><line x1="15" y1="2" x2="15" y2="5"/><line x1="9" y1="19" x2="9" y2="22"/><line x1="15" y1="19" x2="15" y2="22"/><line x1="2" y1="9" x2="5" y2="9"/><line x1="2" y1="15" x2="5" y2="15"/><line x1="19" y1="9" x2="22" y2="9"/><line x1="19" y1="15" x2="22" y2="15"/></svg>`,
  // Família Storage Bucket
  bucket_vault: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6h16l-1.5 13.5a2 2 0 0 1-2 1.5h-9a2 2 0 0 1-2-1.5L4 6z"/><path d="M2 6h20"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/><rect x="10" y="11" width="4" height="4" rx="1"/></svg>`,
  // Família Identidade / Service Account
  iam_key: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="15" r="4"/><path d="M10.85 12.15L19 4"/><path d="M18 5l2 2"/><path d="M15 8l2 2"/></svg>`,
  // Família Relé Automático: Proteção / Surto / Cota
  relay_bolt: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><polyline points="13 7 9 13 12 13 11 17 15 11 12 11 13 7"/></svg>`,
  relay_gauge: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 15l3.5-3.5"/><path d="M20.39 18.39A9 9 0 1 0 3.61 18.39"/><path d="M12 6v2"/><path d="M6 12h2"/><path d="M16 12h2"/></svg>`,
  // Família Gerador de Snapshots de Disco (Clonagem / Backup)
  snapshot_disc: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2.5"/><path d="M4 4h4"/><path d="M4 4v4"/><path d="M20 20h-4"/><path d="M20 20v-4"/></svg>`,
};

function getApiSvg(service) {
  const s = String(service || "").toLowerCase();
  if (s.includes("aiplatform") || s.includes("generativelanguage") || s.includes("ml") || s.includes("vision")) {
    return BREAKER_ICONS.api_ai;
  }
  if (s.includes("cloudbuild") || s.includes("artifactregistry") || s.includes("containerregistry")) {
    return BREAKER_ICONS.api_build;
  }
  if (s.includes("earthengine") || s.includes("maps") || s.includes("geocoding") || s.includes("airquality") || s.includes("places")) {
    return BREAKER_ICONS.api_geo;
  }
  if (s.includes("bigquery") || s.includes("sql") || s.includes("firestore") || s.includes("datastore")) {
    return BREAKER_ICONS.api_data;
  }
  if (s.includes("run.googleapis") || s.includes("cloudfunctions") || s.includes("container.googleapis")) {
    return BREAKER_ICONS.api_container;
  }
  return BREAKER_ICONS.api_plug;
}

function getRelaySvg(category) {
  const c = String(category || "").toUpperCase();
  if (c === "VMS") return BREAKER_ICONS.vm_server;
  if (c === "SNAPSHOTS") return BREAKER_ICONS.snapshot_disc;
  if (c === "BUCKETS") return BREAKER_ICONS.bucket_vault;
  if (c === "IAM") return BREAKER_ICONS.iam_key;
  if (c === "QUOTAS") return BREAKER_ICONS.relay_gauge;
  return BREAKER_ICONS.relay_bolt;
}

// Barramento padrão universal de APIs críticas Google Cloud & IA (BUS-01)
const CRITICAL_API_CIRCUITS = [
  { service: "aiplatform.googleapis.com", label: "Vertex AI Platform", capNote: "Inferência LLM & Endpoints de IA", ref15m: 2000 },
  { service: "generativelanguage.googleapis.com", label: "Gemini Developer API", capNote: "Modelos Generativos & Embeddings", ref15m: 500 },
  { service: "cloudbuild.googleapis.com", label: "Cloud Build CI/CD", capNote: "Pipelines de Build & Automação", ref15m: 200 },
  { service: "compute.googleapis.com", label: "Compute Engine", capNote: "Instâncias de VM, Discos & Rede", ref15m: 1500 },
  { service: "run.googleapis.com", label: "Cloud Run", capNote: "Serviços & Containers Serverless", ref15m: 3000 },
  { service: "bigquery.googleapis.com", label: "BigQuery", capNote: "Consultas Analíticas & Datasets", ref15m: 500 },
  { service: "storage.googleapis.com", label: "Cloud Storage", capNote: "Buckets & Armazenamento de Objetos", ref15m: 3000 },
  { service: "artifactregistry.googleapis.com", label: "Artifact Registry", capNote: "Imagens de Container & Pacotes", ref15m: 600 },
  { service: "cloudfunctions.googleapis.com", label: "Cloud Functions", capNote: "Funções Serverless Orientadas a Eventos", ref15m: 1000 },
  { service: "secretmanager.googleapis.com", label: "Secret Manager", capNote: "Cofre de Segredos & Credenciais", ref15m: 500 },
];

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    closeBreakerModal();
    closeEvidenceModal();
    closeRuleWizard();
  }
});

function showToast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.borderLeftColor = isError ? "#EF4444" : "#10B981";
  el.style.display = "block";
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => {
    el.style.display = "none";
  }, 4600);
}

function fmtDate(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString("pt-BR");
  } catch {
    return iso;
  }
}

function fmtNum(n) {
  if (n === null || n === undefined) return "—";
  if (n === -1) return "Ilimitado (-1)";
  return Number(n).toLocaleString("pt-BR");
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function escJs(s) {
  return String(s ?? "")
    .replace(/\\/g, "\\\\")
    .replace(/'/g, "\\'")
    .replace(/\r/g, "")
    .replace(/\n/g, "\\n")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* Componente visual de Chave Disjuntora Bidirecional (ON / OFF) */
function renderSwitchHtml({ isOn, onClickJs, onLabel = "ON", offLabel = "OFF", title = "" }) {
  const cls = isOn ? "state-on" : "state-off";
  return `
    <button type="button" class="cb-switch ${cls}" onclick="${onClickJs}" title="${esc(title)}">
      <span class="pole pole-on">${esc(onLabel)}</span>
      <span class="pole pole-off">${esc(offLabel)}</span>
    </button>`;
}

function switchTab(tabId) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabId);
  });
  document.querySelectorAll(".tab-pane").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabId}`);
  });
}

async function apiFetch(path, options = {}) {
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!resp.ok) {
    const errText = await resp.text();
    throw new Error(errText || `HTTP ${resp.status}`);
  }
  return resp.json();
}

async function loadDashboard() {
  try {
    STATE = await apiFetch("/api/dashboard");
    renderAll();
  } catch (err) {
    showToast(`Erro ao carregar painel: ${err.message}`, true);
  }
}

function renderAll() {
  if (!STATE) return;
  const { settings, ollama, latest_snapshot, alerts, breaker_events, llm_audits, rules } = STATE;

  document.getElementById("lblProject").textContent = settings.project_id;
  const footProj = document.getElementById("lblFooterProject");
  if (footProj) footProj.textContent = `Projeto ${settings.project_id}`;

  const isArmed = settings.breaker_mode === "ARMED";
  document.getElementById("btnModeDry").className = !isArmed ? "active-dry" : "";
  document.getElementById("btnModeArmed").className = isArmed ? "active-armed" : "";

  const pill = document.getElementById("lblOllamaPill");
  if (ollama.online) {
    pill.className = ollama.model_ready ? "badge badge-ok" : "badge badge-muted";
    pill.textContent = ollama.model_ready
      ? `Ollama • ${settings.llm_model}`
      : `Ollama • pull pendente (${settings.llm_model})`;
  } else {
    pill.className = "badge badge-fault";
    pill.textContent = "Ollama offline";
  }

  const dl = document.getElementById("ollamaModelsList");
  dl.innerHTML = (ollama.installed_models || [])
    .map((m) => `<option value="${esc(m)}"></option>`)
    .join("");

  const openAlerts = (alerts || []).filter((a) => !a.acknowledged);
  const emergencySet = new Set(openAlerts.map((a) => String(a.target_resource || "")));
  if (_EMERGENCY_PREVIEW) {
    emergencySet.add("aiplatform.googleapis.com");
  }

  if (latest_snapshot) {
    document.getElementById("lblLastScan").textContent = `Sync ${fmtDate(latest_snapshot.captured_at)}`;
    const s = latest_snapshot.summary;
    document.getElementById("kpiReq15m").textContent = fmtNum(s.requests_15m);
    document.getElementById("kpiReq24h").textContent = fmtNum(s.requests_24h);
    document.getElementById("kpiErr4xx").textContent = fmtNum(s.errors_4xx_15m);
    document.getElementById("kpiVms").textContent = `${s.running_vms}/${s.total_vms}`;
    document.getElementById("kpiVcpus").textContent = s.running_vcpus;
    document.getElementById("kpiBuckets").textContent = s.total_buckets;
    document.getElementById("kpiPubBuckets").textContent = s.public_buckets;

    const pwEl = document.getElementById("kpiPubWrite");
    pwEl.textContent = s.public_write_buckets;
    pwEl.parentElement.parentElement.className =
      s.public_write_buckets > 0 ? "kpi-item kpi-emergency" : "kpi-item";

    const skEl = document.getElementById("kpiSaKeys");
    skEl.textContent = s.user_managed_sa_keys;
    skEl.parentElement.className =
      s.user_managed_sa_keys > 0 ? "kpi-item kpi-emergency" : "kpi-item";
    document.getElementById("kpiSaActive").textContent = s.active_service_accounts;
    document.getElementById("kpiApiKeys").textContent = s.api_keys_count;

    renderCriticalApisBoard(latest_snapshot.payload, settings, emergencySet);
    renderVmsBreakerBoard(latest_snapshot.payload, settings, emergencySet);
    renderApisTable(emergencySet);
    renderComputeAndBuckets(latest_snapshot.payload, settings, emergencySet);
    renderQuotasAndIam(latest_snapshot.payload, settings);
    renderRegistryAndAuditLogs(latest_snapshot.payload);
  }

  renderRulesBreakerBoard(rules || []);

  let latestLlm = null;
  if (llm_audits && llm_audits.length > 0) {
    latestLlm = llm_audits[0];
    const llmScoreEl = document.getElementById("kpiLlmScore");
    llmScoreEl.textContent =
      latestLlm.status === "OLLAMA_OFFLINE" ? "OFFLINE" : `${latestLlm.risk_score}/100`;
    llmScoreEl.parentElement.className =
      latestLlm.risk_score >= 60 || _EMERGENCY_PREVIEW ? "kpi-item kpi-emergency" : "kpi-item";
    document.getElementById("kpiLlmStatus").textContent = `${latestLlm.status} • ${latestLlm.model}`;
    renderLlmAuditBox(llm_audits);
  }

  renderTopEmergencyBanner(openAlerts, latest_snapshot, latestLlm, settings);
  renderSoundToggleBtn(settings);
  _evaluateAndTriggerAudioAlerts(openAlerts, latestLlm, settings);

  // Resumo rápido dos circuitos no topo
  const activeRulesCount = (rules || []).filter((r) => r.enabled).length;
  const openAlertsCount = openAlerts.length + (_EMERGENCY_PREVIEW ? 2 : 0);
  const sumEl = document.getElementById("lblBoardSummary");
  if (openAlertsCount > 0) {
    sumEl.className = "badge badge-fault";
    sumEl.textContent = `${openAlertsCount} EMERGÊNCIA(S) ATIVA(S) • ${activeRulesCount}/${(rules || []).length} relés ligados`;
  } else {
    sumEl.className = "badge badge-ok";
    sumEl.textContent = `Sistema normal • ${activeRulesCount}/${(rules || []).length} relés ligados`;
  }

  if (!_CHAT_BUSY) {
    renderLlmChat(STATE.llm_chat || []);
  }

  renderAlerts(alerts || []);
  renderBreakerEvents(breaker_events || []);
  renderRulesAndSettings(rules || [], settings);
}

/* ==========================================================================
   PAINEL DE EMERGÊNCIA NO TOPO DA TELA (IMPOSSÍVEL IGNORAR!)
   ========================================================================== */
function inferQuickTripAction(alertItem) {
  const cat = String(alertItem.category || "").toUpperCase();
  const target = String(alertItem.target_resource || "");
  if (cat === "SNAPSHOTS") {
    return { action: "BLOCK_UNAUTHORIZED_SNAPSHOT", label: "Bloquear & Excluir Snapshot", target };
  }
  if (cat === "APIS" || target.endsWith(".googleapis.com")) {
    return { action: "DISABLE_API", label: "Desligar API Agora", target };
  }
  if (cat === "VMS" || target.includes("/")) {
    return { action: "STOP_VM", label: "Desligar VM Agora", target };
  }
  if (cat === "BUCKETS" || target.startsWith("gs://")) {
    const b = target.replace("gs://", "");
    return { action: "CLOSE_BUCKET_PUBLIC", label: "Trancar Bucket Agora", target: b };
  }
  if (cat === "IAM" && target.includes("@")) {
    return { action: "DISABLE_SA_AND_KEYS", label: "Desativar Chave / SA Agora", target };
  }
  return null;
}

function renderTopEmergencyBanner(openAlerts, latestSnapshot, latestLlm, settings) {
  const banner = document.getElementById("emergencyBanner");
  const beacon = document.getElementById("emergBeacon");
  const headline = document.getElementById("emergHeadline");
  const sub = document.getElementById("emergSub");
  const headActions = document.getElementById("emergHeadActions");
  const itemsBox = document.getElementById("emergItemsBox");
  const navPill = document.getElementById("navEmergCount");

  const items = [...openAlerts];

  if (_EMERGENCY_PREVIEW) {
    items.unshift(
      {
        id: -1,
        severity: "CRITICAL",
        category: "APIS",
        rule_name: "[SIMULAÇÃO VISUAL] Surto Crítico de Requisições em Vertex AI",
        target_resource: "aiplatform.googleapis.com",
        message: "Detectadas 14.820 req/15m acima do limite operacional (possível abuso de credencial ou exfiltração).",
      },
      {
        id: -2,
        severity: "CRITICAL",
        category: "VMS",
        rule_name: "[SIMULAÇÃO VISUAL] Instância Não Reconhecida Fora da Baseline",
        target_resource: "us-central1-a/miner-rogue-gpu-01",
        message: "Máquina virtual fora da lista aprovada detectada em execução com GPU anexada.",
      }
    );
  }

  if (items.length === 0) {
    banner.className = "status-banner is-nominal";
    beacon.className = "beacon beacon-ok";
    headline.textContent = "SISTEMA NORMAL — Nenhuma emergência ativa";
    sub.textContent =
      "Todos os serviços ligados estão dentro da baseline. Recursos desligados (OFF) aparecem em cinza neutro.";
    headActions.innerHTML = "";
    itemsBox.style.display = "none";
    itemsBox.innerHTML = "";
    navPill.style.display = "none";
    document.title = "GCP Circuit Breaker";
    return;
  }

  const hasCritical = items.some((x) => x.severity === "CRITICAL" || x.severity === "HIGH");
  banner.className = hasCritical ? "status-banner is-emergency" : "status-banner is-warning";
  beacon.className = hasCritical ? "beacon beacon-emerg" : "beacon beacon-warn";
  headline.textContent = hasCritical
    ? `EMERGÊNCIA ATIVA — ${items.length} violação(ões) exigem atenção imediata`
    : `ATENÇÃO OPERACIONAL — ${items.length} alerta(s) ativo(s)`;
  sub.textContent = _EMERGENCY_PREVIEW
    ? "Modo de teste visual ativo (nenhuma alteração real foi feita na GCP). Clique em qualquer alerta abaixo para inspecionar a origem e o log numerado."
    : "Clique sobre qualquer alerta abaixo para ver de onde a informação foi obtida, o log bruto e a linha exata da evidência.";

  headActions.innerHTML = !_EMERGENCY_PREVIEW
    ? `<button class="btn btn-sm" onclick="ackAllAlerts()">Reconhecer Todos (${items.length})</button>`
    : `<button class="btn btn-sm" onclick="toggleEmergencyPreview()">Fechar Simulação</button>`;

  itemsBox.style.display = "flex";
  itemsBox.innerHTML = items
    .slice(0, 8)
    .map((a) => {
      const quick = inferQuickTripAction(a);
      return `
        <div class="emerg-item clickable-alert" onclick="inspectAlertEvidence(${a.id})" title="Clique para ver a fonte da coleta, o log bruto e a linha exata">
          <div style="max-width:840px;">
            <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:5px;">
              <span class="badge ${a.severity === "WARNING" ? "badge-warn" : "badge-fault"}">${esc(a.severity)}</span>
              <strong style="font-size:15.5px; color:var(--text-1);">${esc(a.rule_name)}</strong>
              <span class="code-dim">${esc(a.target_resource)}</span>
              <span class="inspect-hint">Ver Origem &amp; Log ↗</span>
            </div>
            <div style="font-size:14px; color:var(--text-2);">${esc(a.message)}</div>
          </div>
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;" onclick="event.stopPropagation()">
            ${quick && a.id > 0
          ? `<button class="btn btn-emergency btn-sm" onclick="promptCircuitSwitch('${escJs(quick.action)}', '${escJs(quick.target)}', '${escJs(quick.target)}')">${esc(quick.label)}</button>`
          : ""
        }
            ${a.id > 0
          ? `<button class="btn btn-sm" onclick="ackAlert(${a.id})">Reconhecer</button>`
          : `<span class="badge badge-warn">Prévia Visual</span>`
        }
          </div>
        </div>`;
    })
    .join("");

  navPill.style.display = "inline-block";
  navPill.textContent = String(items.length);
  document.title = `[! EMERGÊNCIA (${items.length}) !] GCP Circuit Breaker`;
}

/* ==========================================================================
   QUADRO PRINCIPAL — BARRAMENTO 01 (APIS CRÍTICAS)
   ========================================================================== */
function getActivelyBlockedApis(rules, settings) {
  const allRules = rules || [];
  const globalForbidden = new Set(settings?.forbidden_enabled_apis || []);
  const dedicatedServices = new Set();
  const activeBlocked = new Set();

  for (const r of allRules) {
    if (r.rule_type !== "forbidden_api_enabled") continue;
    const svcs = r.params?.services;
    if (Array.isArray(svcs) && svcs.length > 0) {
      for (const s of svcs) {
        dedicatedServices.add(s);
        if (r.enabled) activeBlocked.add(s);
      }
    }
  }

  for (const r of allRules) {
    if (r.rule_type !== "forbidden_api_enabled" || !r.enabled) continue;
    const svcs = r.params?.services;
    if (!Array.isArray(svcs) || svcs.length === 0) {
      const excluded = new Set([...(r.params?.exclude_services || []), ...dedicatedServices]);
      for (const s of globalForbidden) {
        if (!excluded.has(s)) activeBlocked.add(s);
      }
    }
  }
  return activeBlocked;
}

function renderCriticalApisBoard(payload, settings, emergencySet = new Set()) {
  const apiMap = new Map((payload.apis?.apis || []).map((a) => [a.service, a]));
  const forbidden = new Set(settings?.forbidden_enabled_apis || []);
  const activelyBlocked = getActivelyBlockedApis(STATE?.rules || [], settings);

  // Combina os circuitos padrão universais com quaisquer APIs adicionais bloqueadas ou monitoradas por relés customizados
  const circuits = [...CRITICAL_API_CIRCUITS];
  const seen = new Set(circuits.map((c) => c.service));
  for (const svc of forbidden) {
    if (svc && !seen.has(svc)) {
      seen.add(svc);
      circuits.push({
        service: svc,
        label: svc.replace(".googleapis.com", ""),
        capNote: activelyBlocked.has(svc) ? "Na lista de bloqueio do projeto" : "Relé de bloqueio desligado",
        ref15m: 200,
      });
    }
  }
  for (const r of STATE?.rules || []) {
    if (r.enabled && r.rule_type === "api_requests_15m_gt") {
      for (const svc of r.params?.services || []) {
        if (svc && !seen.has(svc)) {
          seen.add(svc);
          circuits.push({
            service: svc,
            label: svc.replace(".googleapis.com", ""),
            capNote: `Relé ativo: máx. ${fmtNum(r.params?.max_requests_15m || 1000)} req/15m`,
            ref15m: Number(r.params?.max_requests_15m) || 1000,
          });
        }
      }
    }
  }

  let energizedCount = 0;

  const cardsHtml = circuits.map((item, idx) => {
    const live = apiMap.get(item.service) || {
      service: item.service,
      enabled: false,
      requests_15m: 0,
      errors_4xx_15m: 0,
      requests_24h: 0,
    };
    const isOn = Boolean(live.enabled);
    if (isOn) energizedCount += 1;

    const isEmerg =
      emergencySet.has(item.service) ||
      (isOn && activelyBlocked.has(item.service));

    const cardStateCls = isEmerg ? "is-emergency" : isOn ? "" : "is-isolated";
    const stateLabel = isEmerg ? "EMERGÊNCIA ATIVA" : isOn ? "Ligado (ON)" : "Desligado (OFF)";

    const code = `CB-API-${String(idx + 1).padStart(2, "0")}`;
    const pct = isOn ? Math.min(100, Math.max(5, Math.round((live.requests_15m / item.ref15m) * 100))) : 0;
    const nextAction = isOn ? "DISABLE_API" : "ENABLE_API";
    const noteText = activelyBlocked.has(item.service) ? "Bloqueada fora de uso autorizado" : item.capNote;

    return `
      <div class="cb-card ${cardStateCls}">
        <div class="cb-card-top">
          <div class="cb-identity">
            <span class="cb-icon-box type-api" title="Disjuntor de Serviço / API">${getApiSvg(item.service)}</span>
            <div>
              <div class="cb-id-tag">
                <span>${code}</span>
                <span>&bull;</span>
                ${isEmerg ? `<span class="badge badge-fault">EMERGÊNCIA</span>` : `<span>${stateLabel}</span>`}
              </div>
              <div class="cb-name">${esc(item.label)}</div>
              <div class="cb-target">${esc(item.service)}</div>
            </div>
          </div>
          ${renderSwitchHtml({
      isOn,
      onClickJs: `promptCircuitSwitch('${nextAction}', '${escJs(item.service)}', '${escJs(item.label)}')`,
      title: isOn ? "Clique para desligar esta API" : "Clique para ligar esta API",
    })}
        </div>
        <div class="cb-meter-wrap">
          <div class="cb-metrics-row">
            <span>15m: <strong>${fmtNum(live.requests_15m)}</strong> req</span>
            <span>4xx: <strong>${fmtNum(live.errors_4xx_15m)}</strong></span>
            <span>24h: ${fmtNum(live.requests_24h)}</span>
          </div>
          <div class="cb-bar-track">
            <div class="cb-bar-fill" style="width:${isEmerg ? 100 : isOn ? pct : 0}%;"></div>
          </div>
          <div class="cb-note">${esc(noteText)}</div>
        </div>
      </div>`;
  }).join("");

  document.getElementById("criticalApisBoard").innerHTML = cardsHtml;
  document.getElementById("lblApiBusMeta").textContent =
    `${energizedCount} ligadas (ON) / ${circuits.length - energizedCount} desligadas (OFF)`;
}

/* ==========================================================================
   QUADRO PRINCIPAL — BARRAMENTO 02 (MÁQUINAS VIRTUAIS)
   ========================================================================== */
function renderVmsBreakerBoard(payload, settings, emergencySet = new Set()) {
  const known = new Set(settings.allowed_known_vms || []);
  const allowedSnaps = new Set(settings.allowed_known_snapshots || []);
  const allowedScheds = new Set(settings.allowed_snapshot_schedules || []);
  const vms = payload.compute?.vms || [];
  const snapshots = payload.compute?.snapshots || [];
  const snapLock = payload.compute?.snapshot_deny_policy || { locked: false };
  let runningCount = 0;

  // Verifica se existe algum snapshot manual fora da lista autorizada
  const unauthSnaps = snapshots.filter((sn) => {
    if (allowedSnaps.has(sn.name)) return false;
    if (sn.auto_created && (!allowedScheds.size || allowedScheds.has(sn.schedule_policy))) return false;
    return true;
  });

  const isSnapGeneratorOpen = !snapLock.locked; // ON = geração manual liberada; OFF = geração bloqueada via IAM v2 Deny Policy
  const snapNextAction = isSnapGeneratorOpen ? "LOCK_SNAPSHOT_GENERATION" : "UNLOCK_SNAPSHOT_GENERATION";
  const snapCardCls = unauthSnaps.length > 0 ? "is-warning" : isSnapGeneratorOpen ? "" : "is-isolated";

  const snapGeneratorCardHtml = `
    <div class="cb-card ${snapCardCls}">
      <div class="cb-card-top">
        <div class="cb-identity">
          <span class="cb-icon-box type-snap" title="Relé Gerador de Snapshots de Disco (compute.disks.createSnapshot)">${BREAKER_ICONS.snapshot_disc}</span>
          <div>
            <div class="cb-id-tag">
              <span>CB-SNAP-00</span>
              <span>&bull;</span>
              ${unauthSnaps.length > 0
      ? `<span class="badge badge-warn">WARNING (${unauthSnaps.length})</span>`
      : `<span>${isSnapGeneratorOpen ? "Liberado (ON)" : "Bloqueado (OFF)"}</span>`
    }
            </div>
            <div class="cb-name">Gerador de Snapshots</div>
            <div class="cb-target">${isSnapGeneratorOpen ? "Criação manual aberta" : "Trava IAM v2 Deny Ativa"}</div>
          </div>
        </div>
        ${renderSwitchHtml({
      isOn: isSnapGeneratorOpen,
      onClickJs: `promptCircuitSwitch('${snapNextAction}', 'global-snapshots', 'Gerador Manual de Snapshots')`,
      title: isSnapGeneratorOpen
        ? "Clique para BLOQUEAR geração manual de snapshots (IAM v2 Deny Policy)"
        : "Clique para AUTORIZAR/LIBERAR geração manual de snapshots",
    })}
      </div>
      <div class="cb-meter-wrap">
        <div class="cb-metrics-row">
          <span>Total: <strong>${snapshots.length}</strong> snapshots</span>
          <span>${unauthSnaps.length > 0
      ? `<strong style="color:#F59E0B;">${unauthSnaps.length} não autorizado(s)</strong>`
      : "0 não autorizados"
    }</span>
        </div>
        <div class="cb-bar-track">
          <div class="cb-bar-fill" style="width:${unauthSnaps.length > 0 ? 100 : isSnapGeneratorOpen ? 35 : 0}%; ${unauthSnaps.length > 0 ? "background:#F59E0B;" : ""}"></div>
        </div>
        <div class="cb-note">
          Backups agendados oficiais continuam isentos e protegidos.
        </div>
      </div>
    </div>`;

  const html = vms
    .map((v, idx) => {
      const isOn = v.status === "RUNNING";
      if (isOn) runningCount += 1;
      const inBase = known.has(v.name);
      const target = `${v.zone}/${v.name}`;
      const isEmerg =
        emergencySet.has(v.name) ||
        emergencySet.has(target) ||
        (isOn && (!inBase || v.gpus > 0));

      const cardStateCls = isEmerg ? "is-emergency" : isOn ? "" : "is-isolated";
      const code = `CB-VM-${String(idx + 1).padStart(2, "0")}`;
      const nextAction = isOn ? "STOP_VM" : "START_VM";
      const cpuPct = Math.min(100, Math.round((v.vcpus / 16) * 100));

      return `
        <div class="cb-card ${cardStateCls}">
          <div class="cb-card-top">
            <div class="cb-identity">
              <span class="cb-icon-box type-vm" title="Disjuntor de Máquina Virtual (Compute Hardware)">${v.gpus > 0 ? BREAKER_ICONS.vm_gpu : BREAKER_ICONS.vm_server}</span>
              <div>
                <div class="cb-id-tag">
                  <span>${code}</span>
                  <span>&bull;</span>
                  ${isEmerg ? `<span class="badge badge-fault">EMERGÊNCIA</span>` : `<span>${isOn ? "Ligado (ON)" : "Desligado (OFF)"}</span>`}
                </div>
                <div class="cb-name">${esc(v.name)}</div>
                <div class="cb-target">${esc(v.zone)} &bull; ${esc(v.machine_type)}</div>
              </div>
            </div>
            ${renderSwitchHtml({
        isOn,
        onClickJs: `promptCircuitSwitch('${nextAction}', '${escJs(target)}', 'VM ${escJs(v.name)}')`,
        title: isOn ? "Clique para desligar esta VM" : "Clique para ligar esta VM",
      })}
          </div>
          <div class="cb-meter-wrap">
            <div class="cb-metrics-row">
              <span><strong>${v.vcpus}</strong> vCPUs &bull; ${v.gpus} GPU</span>
              <span>${inBase ? "Baseline OK" : `<strong style="color:#EF4444;">FORA DA BASELINE</strong>`}</span>
            </div>
            <div class="cb-bar-track">
              <div class="cb-bar-fill" style="width:${isEmerg ? 100 : isOn ? cpuPct : 0}%;"></div>
            </div>
            <div class="cb-note" style="font-family:var(--font-mono);">
              IP: ${esc(v.internal_ip || "—")} / Ext: ${esc(v.external_ip || "nenhum")}
            </div>
          </div>
        </div>`;
    })
    .join("");

  document.getElementById("vmsBreakerBoard").innerHTML = snapGeneratorCardHtml + html;
  document.getElementById("lblVmBusMeta").textContent =
    `Snapshots: ${snapLock.locked ? "Bloqueados (OFF)" : "Liberados (ON)"} • VMs: ${runningCount} ligadas (ON) / ${vms.length - runningCount} desligadas (OFF)`;
}

/* ==========================================================================
   QUADRO PRINCIPAL — BARRAMENTO 03 (RELÉS AUTOMÁTICOS / REGRAS)
   ========================================================================== */
function renderRulesBreakerBoard(rules) {
  const html = rules
    .map((r, idx) => {
      const isOn = Boolean(r.enabled);
      const code = `REL-${String(idx + 1).padStart(2, "0")}`;
      return `
        <div class="cb-card ${isOn ? "" : "is-isolated"}">
          <div class="cb-card-top">
            <div class="cb-identity">
              <span class="cb-icon-box type-relay" title="Relé Automático de Proteção (${esc(r.category)})">${getRelaySvg(r.category)}</span>
              <div>
                <div class="cb-id-tag">${code} &bull; ${esc(r.category)} &bull; ${isOn ? "Ligado (ON)" : "Desligado (OFF)"}</div>
                <div class="cb-name">${esc(r.name)}</div>
                <div class="cb-target">Ação: ${esc(r.action)}</div>
              </div>
            </div>
            ${renderSwitchHtml({
        isOn,
        onClickJs: `toggleRuleById('${escJs(r.id)}')`,
        title: isOn ? "Desativar este relé automático" : "Armar este relé automático",
      })}
          </div>
          <div class="cb-note" style="border-top:1px solid var(--border); padding-top:10px; margin-top:0; display:flex; flex-direction:column; gap:8px;">
            <div>${esc(r.description)}</div>
            <div>
              <button class="btn btn-sm" style="padding:3px 9px; font-size:11.5px;" onclick="openRuleWizard('${escJs(r.id)}')">Configurar no Wizard</button>
            </div>
          </div>
        </div>`;
    })
    .join("");

  document.getElementById("rulesBreakerBoard").innerHTML = html;
}

/* ==========================================================================
   ALERTAS, HISTÓRICO E TABELAS COMPLETAS COM SWITCHES INDIVIDUAIS
   ========================================================================== */
function renderAlerts(alerts) {
  const box = document.getElementById("alertsList");
  const ackAllBtn = document.getElementById("btnAckAllPanel");
  const activeAlerts = alerts.filter((a) => !a.acknowledged);
  const ackedAlerts = alerts.filter((a) => a.acknowledged);

  if (ackAllBtn) {
    ackAllBtn.style.display = activeAlerts.length > 0 ? "inline-flex" : "none";
    ackAllBtn.textContent = `Reconhecer todos (${activeAlerts.length})`;
  }

  const renderCard = (a, isAcked) => `
    <div class="row-card clickable-alert ${!isAcked
      ? a.severity === "CRITICAL"
        ? "is-critical"
        : a.severity === "WARNING"
          ? "is-warning"
          : ""
      : "acked"
    }" onclick="inspectAlertEvidence(${a.id})" title="Clique para inspecionar a origem da coleta, o log e a linha exata">
      <div class="row-top">
        <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; min-width:0;">
          <span class="badge ${isAcked
      ? "badge-muted"
      : a.severity === "CRITICAL"
        ? "badge-fault"
        : a.severity === "WARNING"
          ? "badge-warn"
          : "badge-muted"
    }">${esc(isAcked ? `${a.severity} • RECONHECIDO` : a.severity)}</span>
          <strong style="font-size:14px;">${esc(a.rule_name)}</strong>
          <span class="code-dim">${esc(a.target_resource)}</span>
        </div>
        <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;" onclick="event.stopPropagation()">
          <span style="font-size:12px; color:var(--text-3); font-family:var(--font-mono); white-space:nowrap;">${fmtDate(a.created_at)}</span>
          <button type="button" class="btn btn-sm" onclick="inspectAlertEvidence(${a.id})">Ver Origem &amp; Log ↗</button>
          ${!isAcked ? `<button type="button" class="btn btn-sm" onclick="ackAlert(${a.id})">Reconhecer</button>` : ""}
        </div>
      </div>
      <div style="margin: 6px 0; color:var(--text-2); font-size:13.5px;">${esc(a.message)}</div>
      <div style="font-size:12px; color:var(--text-3);">Resposta do Disjuntor: <code>${esc(a.breaker_status)}</code></div>
    </div>`;

  const activeHtml = activeAlerts.length
    ? activeAlerts.slice(0, 20).map((a) => renderCard(a, false)).join("")
    : `<div style="padding:12px 14px; border:1px solid var(--ok-border); background:var(--ok-bg); border-radius:8px; display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap;">
        <span class="badge badge-ok">Postura íntegra — nenhum alerta ativo</span>
        <span style="font-size:12.5px; color:var(--text-2);">Todos os circuitos ativos operam dentro da baseline.</span>
      </div>`;

  const ackedHtml = ackedAlerts.length
    ? `<details style="margin-top:14px;">
        <summary style="cursor:pointer; font-family:var(--font-mono); font-size:12px; font-weight:600; color:var(--text-2); padding:6px 2px;">
          Histórico de alertas já reconhecidos (${ackedAlerts.length})
        </summary>
        <div style="margin-top:10px;">
          ${ackedAlerts.slice(0, 20).map((a) => renderCard(a, true)).join("")}
        </div>
      </details>`
    : "";

  box.innerHTML = activeHtml + ackedHtml;
}

/* ==========================================================================
   INSPETOR FORENSE DE ORIGEM, PAYLOAD E LOGS NUMERADOS LINHA A LINHA
   ========================================================================== */
function renderNumberedCodeBlock(numberedObj) {
  if (!numberedObj || !Array.isArray(numberedObj.lines)) {
    return `<div style="color:var(--text-3);">Sem conteúdo bruto disponível.</div>`;
  }
  const rows = numberedObj.lines
    .map(
      (ln) => `
      <div class="code-line ${ln.highlight ? "is-hit" : ""}">
        <span class="code-line-num">L${String(ln.line).padStart(2, "0")}</span>
        <span class="code-line-text">${esc(ln.text)}</span>
        <span class="code-hit-tag">${ln.highlight ? "◄ LINHA DA EVIDÊNCIA" : ""}</span>
      </div>`
    )
    .join("");
  return `<div class="code-viewer">${rows}</div>`;
}

function closeEvidenceModal() {
  document.getElementById("evidenceModal").classList.remove("open");
}

async function inspectAlertEvidence(alertId) {
  const modal = document.getElementById("evidenceModal");
  const titleEl = document.getElementById("evTitle");
  const subEl = document.getElementById("evSubtitle");
  const bodyEl = document.getElementById("evBody");

  modal.classList.add("open");

  // Suporte também aos alertas da Simulação Visual (id < 0)
  if (alertId < 0) {
    const isApi = alertId === -1;
    titleEl.textContent = isApi
      ? "[SIMULAÇÃO] Surto Crítico de Requisições — Vertex AI"
      : "[SIMULAÇÃO] Instância Fora da Baseline — miner-rogue-gpu-01";
    subEl.textContent = "Demonstração local de rastreabilidade forense (fonte primária + log numerado por linha)";
    const sampleLines = isApi
      ? [
        { line: 1, text: "{", highlight: false },
        { line: 2, text: '  "service": "aiplatform.googleapis.com",', highlight: true },
        { line: 3, text: '  "enabled": true,', highlight: false },
        { line: 4, text: '  "requests_15m": 14820,', highlight: true },
        { line: 5, text: '  "threshold_max_15m": 1500', highlight: true },
        { line: 6, text: "}", highlight: false },
      ]
      : [
        { line: 1, text: "{", highlight: false },
        { line: 2, text: '  "name": "miner-rogue-gpu-01",', highlight: true },
        { line: 3, text: '  "zone": "us-central1-a",', highlight: false },
        { line: 4, text: '  "status": "RUNNING",', highlight: true },
        { line: 5, text: '  "gpus": 1', highlight: true },
        { line: 6, text: "}", highlight: false },
      ];
    bodyEl.innerHTML = `
      <div>
        <div class="prov-meta-grid">
          <div class="prov-box">
            <div class="prov-label">Fonte Primária da Detecção</div>
            <div class="prov-val">${isApi ? "Cloud Monitoring TimeSeries (serviceruntime/api/request_count)" : "Compute Engine API (instances.aggregatedList)"}</div>
          </div>
          <div class="prov-box">
            <div class="prov-label">Linhas Exatas da Evidência</div>
            <div class="prov-val">L02, L04, L05</div>
          </div>
        </div>
        ${renderNumberedCodeBlock({ lines: sampleLines })}
      </div>`;
    return;
  }

  titleEl.textContent = `Carregando evidência forense do alerta #${alertId}...`;
  subEl.textContent = "Consultando origem da coleta e buscando Cloud Audit Logs correlacionados na GCP...";
  bodyEl.innerHTML = `<div style="color:var(--text-2); padding:12px 0;">Buscando payload bruto e entradas do Cloud Logging (cloudaudit.googleapis.com)...</div>`;

  try {
    const data = await apiFetch(`/api/alerts/${alertId}/evidence`);
    const { alert, provenance, audit_logs } = data;
    _renderEvidenceModalData({
      titleText: `${alert.rule_name} (${alert.target_resource})`,
      subText: `Alerta #${alert.id} • Detectado em ${fmtDate(alert.created_at)} • Severidade ${alert.severity}`,
      targetLabel: alert.target_resource,
      provenance,
      audit_logs,
    });
  } catch (err) {
    bodyEl.innerHTML = `<div class="prov-box" style="border-color:var(--emerg-border); color:#FCA5A5;">Falha ao carregar evidência forense: ${esc(err.message)}</div>`;
  }
}

function _renderEvidenceModalData({ titleText, subText, targetLabel, provenance, audit_logs }) {
  const titleEl = document.getElementById("evTitle");
  const subEl = document.getElementById("evSubtitle");
  const bodyEl = document.getElementById("evBody");

  const matchedSrc =
    (provenance?.numbered_source?.matched_lines || []).map((n) => `L${String(n).padStart(2, "0")}`).join(", ") || "—";

  titleEl.textContent = titleText;
  subEl.textContent = subText;

  const logsHtml =
    audit_logs && audit_logs.entries && audit_logs.entries.length > 0
      ? audit_logs.entries
        .map((entry) => {
          const hitLines = (entry.numbered_log?.matched_lines || [])
            .map((n) => `L${String(n).padStart(2, "0")}`)
            .join(", ");
          return `
              <div class="audit-entry-card">
                <div class="audit-entry-head">
                  <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
                    <span class="badge badge-ok">LOG #${entry.index}</span>
                    <strong>${esc(entry.method || entry.service)}</strong>
                    <span class="code-dim">insertId: ${esc(entry.insert_id || "—")}</span>
                    <span class="code-dim">Linhas lidas: ${esc(hitLines || "—")}</span>
                  </div>
                  <span style="font-family:var(--font-mono); font-size:12px; color:var(--text-2);">${fmtDate(entry.timestamp)}</span>
                </div>
                <div style="padding:10px 16px; font-size:13px; color:var(--text-2); border-bottom:1px solid var(--border); display:flex; gap:18px; flex-wrap:wrap;">
                  <span>Autor: <code>${esc(entry.principal || "sistema")}</code></span>
                  <span>IP: <code>${esc(entry.caller_ip || "internal")}</code></span>
                  <span>Log: <code>${esc(entry.log_name.split("/").slice(-1)[0] || entry.log_name)}</code></span>
                </div>
                ${renderNumberedCodeBlock(entry.numbered_log)}
              </div>`;
        })
        .join("")
      : `<div class="prov-box" style="color:var(--text-2);">
          Nenhum registro adicional retornado nos Cloud Audit Logs para <code>${esc(targetLabel)}</code> nos últimos 30 dias (consulte o payload primário numerado no Bloco 1 acima).
          ${audit_logs?.filter_used ? `<div style="margin-top:8px; font-family:var(--font-mono); font-size:11.5px; color:var(--text-3);">Filtro executado: ${esc(audit_logs.filter_used)}</div>` : ""}
        </div>`;

  bodyEl.innerHTML = `
    <div>
      <div style="font-size:15px; font-weight:700; margin-bottom:10px;">
        1. Registro Primário Onde a Informação Foi Lida (Numerado Linha a Linha)
      </div>
      <div class="prov-meta-grid">
        <div class="prov-box">
          <div class="prov-label">Origem / Mecanismo de Leitura</div>
          <div class="prov-val">${esc(provenance.source_title || provenance.source_kind)}</div>
        </div>
        <div class="prov-box">
          <div class="prov-label">Endpoint GCP Consultado</div>
          <div class="prov-val">${esc(provenance.gcp_endpoint || "—")}</div>
        </div>
        <div class="prov-box">
          <div class="prov-label">Coletor &amp; Avaliador</div>
          <div class="prov-val">${esc(provenance.collector_ref || "")} &rarr; ${esc(provenance.evaluator_ref || "")}</div>
        </div>
        <div class="prov-box">
          <div class="prov-label">Linhas Exatas da Evidência</div>
          <div class="prov-val" style="color:#FCA5A5; font-weight:700;">${esc(matchedSrc)} (de ${provenance.numbered_source?.total_lines || 0} linhas)</div>
        </div>
      </div>
      ${renderNumberedCodeBlock(provenance.numbered_source)}
    </div>

    <div>
      <div style="display:flex; justify-content:space-between; align-items:baseline; gap:12px; flex-wrap:wrap; margin-bottom:10px;">
        <div style="font-size:15px; font-weight:700;">
          2. Logs Brutos Originais no Cloud Audit Logs (${audit_logs?.entries_count || 0} registro(s))
        </div>
        <span style="font-family:var(--font-mono); font-size:11.5px; color:var(--text-3);">
          ${esc(audit_logs?.query_endpoint || "")}
        </span>
      </div>
      ${audit_logs?.filter_used
      ? `<div class="prov-box" style="margin-bottom:12px;">
              <div class="prov-label">Filtro Cloud Logging Executado</div>
              <div class="prov-val">${esc(audit_logs.filter_used)}</div>
            </div>`
      : ""
    }
      ${logsHtml}
    </div>`;
}

async function inspectLlmFindingEvidence(auditId, findingIdx) {
  const modal = document.getElementById("evidenceModal");
  document.getElementById("evTitle").textContent = `Carregando linha do log do achado Gemma 4...`;
  document.getElementById("evSubtitle").textContent = "Localizando registro exato no snapshot e consultando Cloud Audit Logs na GCP...";
  document.getElementById("evBody").innerHTML = `<div style="color:var(--text-2); padding:12px 0;">Buscando linhas numeradas do log...</div>`;
  modal.classList.add("open");

  try {
    const data = await apiFetch(`/api/llm/audits/${auditId}/findings/${findingIdx}/evidence`);
    _renderEvidenceModalData({
      titleText: data.title,
      subText: data.subtitle,
      targetLabel: data.title,
      provenance: data.provenance,
      audit_logs: data.audit_logs,
    });
  } catch (err) {
    document.getElementById("evBody").innerHTML = `<div class="prov-box" style="border-color:var(--emerg-border); color:#FCA5A5;">Falha ao carregar linha do log: ${esc(err.message)}</div>`;
  }
}

async function inspectIpAuditLogs(ipAddr) {
  const cleanIp = String(ipAddr || "")
    .replace(/\(.*?\)/g, "")
    .split(",")[0]
    .trim();
  if (!cleanIp || cleanIp === "internal" || cleanIp === "gce-internal-metadata") return;

  const entries = STATE?.latest_snapshot?.payload?.registry?.audit_entries || [];
  const matchedLocal = entries
    .filter((e) => String(e.caller_ip || "").trim() === cleanIp)
    .map((e) => e.raw_entry || e);

  const modal = document.getElementById("evidenceModal");
  document.getElementById("evTitle").textContent = `Carregando logs do IP ${cleanIp}...`;
  document.getElementById("evSubtitle").textContent = "Consultando registros locais e Cloud Audit Logs na GCP para este IP de origem...";
  document.getElementById("evBody").innerHTML = `<div style="color:var(--text-2); padding:12px 0;">Buscando linhas numeradas do log...</div>`;
  modal.classList.add("open");

  try {
    const data = await apiFetch("/api/forensics/inspect", {
      method: "POST",
      body: JSON.stringify({
        title: `Rastreamento Forense de IP — ${cleanIp}`,
        subtitle: `${matchedLocal.length} entrada(s) na janela local • Consulta direta em cloudaudit.googleapis.com`,
        target: cleanIp,
        category: "AUDIT_LOGS",
        source_kind: "CALLER_IP_AUDIT_CORRELATION",
        source_title: `Entradas da Auditoria Local Associadas ao IP ${cleanIp}`,
        raw_record: matchedLocal.length
          ? matchedLocal.slice(0, 8)
          : { callerIp: cleanIp, note: "Consultando histórico estendido diretamente no Cloud Logging abaixo." },
        highlight_terms: [cleanIp, "callerIp", "principalEmail", "methodName"],
        fetch_gcp_logs: true,
      }),
    });
    _renderEvidenceModalData({
      titleText: data.title,
      subText: data.subtitle,
      targetLabel: cleanIp,
      provenance: data.provenance,
      audit_logs: data.audit_logs,
    });
  } catch (err) {
    document.getElementById("evBody").innerHTML = `<div class="prov-box" style="border-color:var(--emerg-border); color:#FCA5A5;">Falha ao consultar IP: ${esc(err.message)}</div>`;
  }
}

async function inspectAuditLogEntry(idx) {
  const entries = STATE?.latest_snapshot?.payload?.registry?.audit_entries || [];
  const e = entries[idx];
  if (!e) return;

  const modal = document.getElementById("evidenceModal");
  document.getElementById("evTitle").textContent = `Carregando linha do log — ${e.method || e.service}...`;
  document.getElementById("evSubtitle").textContent = "Formatando entrada bruta numerada linha a linha...";
  document.getElementById("evBody").innerHTML = `<div style="color:var(--text-2); padding:12px 0;">Carregando registro completo...</div>`;
  modal.classList.add("open");

  try {
    const data = await apiFetch("/api/forensics/inspect", {
      method: "POST",
      body: JSON.stringify({
        title: `Log de Auditoria — ${e.method || e.service}`,
        subtitle: `${fmtDate(e.timestamp)} • Autor: ${e.principal || "sistema"} • IP: ${e.caller_ip || "internal"}`,
        target: e.principal || e.resource || e.service,
        category: e.principal && e.principal.includes("@") ? "IAM" : "",
        source_kind: "CLOUD_AUDIT_LOG_ENTRY",
        source_title: `Registro Coletado em ${e.log_name || "cloudaudit.googleapis.com"}`,
        raw_record: e.raw_entry || e,
        highlight_terms: [e.principal, e.method, e.caller_ip, e.insert_id, e.resource].filter(Boolean),
        fetch_gcp_logs: !e.raw_entry,
      }),
    });
    _renderEvidenceModalData({
      titleText: data.title,
      subText: data.subtitle,
      targetLabel: e.principal || e.resource || e.service,
      provenance: data.provenance,
      audit_logs: data.audit_logs,
    });
  } catch (err) {
    document.getElementById("evBody").innerHTML = `<div class="prov-box" style="border-color:var(--emerg-border); color:#FCA5A5;">Falha ao inspecionar log: ${esc(err.message)}</div>`;
  }
}

async function inspectBreakerEvent(idx) {
  const events = STATE?.breaker_events || [];
  const ev = events[idx];
  if (!ev) return;

  const modal = document.getElementById("evidenceModal");
  document.getElementById("evTitle").textContent = `Inspecionando evento — ${ev.action} (${ev.target_resource})...`;
  document.getElementById("evSubtitle").textContent = "Consultando registro de acionamento e logs da GCP...";
  document.getElementById("evBody").innerHTML = `<div style="color:var(--text-2); padding:12px 0;">Buscando Cloud Audit Logs correlacionados...</div>`;
  modal.classList.add("open");

  try {
    const data = await apiFetch("/api/forensics/inspect", {
      method: "POST",
      body: JSON.stringify({
        title: `Evento do Disjuntor — ${ev.action} em ${ev.target_resource}`,
        subtitle: `${fmtDate(ev.executed_at)} • Modo: ${ev.mode} • Gatilho: ${ev.trigger_source}`,
        target: ev.target_resource,
        category: ev.target_resource.includes("@") ? "IAM" : ev.target_resource.endsWith(".googleapis.com") ? "APIS" : "",
        source_kind: "BREAKER_EXECUTION_LOG",
        source_title: "Registro de Acionamento do GCP Circuit Breaker",
        raw_record: ev,
        highlight_terms: [ev.action, ev.target_resource, ev.trigger_source],
        fetch_gcp_logs: true,
      }),
    });
    _renderEvidenceModalData({
      titleText: data.title,
      subText: data.subtitle,
      targetLabel: ev.target_resource,
      provenance: data.provenance,
      audit_logs: data.audit_logs,
    });
  } catch (err) {
    document.getElementById("evBody").innerHTML = `<div class="prov-box" style="border-color:var(--emerg-border); color:#FCA5A5;">Falha ao inspecionar evento: ${esc(err.message)}</div>`;
  }
}

function renderBreakerEvents(events) {
  const box = document.getElementById("breakerEventsList");
  if (!events.length) {
    box.innerHTML = `<div style="color:var(--text-3); font-size:13px;">Nenhuma ação automática ou manual registrada até o momento.</div>`;
    return;
  }
  const resetActions = new Set(["ENABLE_API", "START_VM", "ENABLE_SERVICE_ACCOUNT", "UNLOCK_SNAPSHOT_GENERATION"]);
  box.innerHTML = events
    .slice(0, 25)
    .map((e, idx) => {
      const isDry = e.mode === "DRY_RUN";
      const isReset = resetActions.has(e.action);
      const badgeCls = isDry ? "badge-muted" : isReset ? "badge-ok" : "badge-fault";
      return `
      <div class="row-card clickable-alert" onclick="inspectBreakerEvent(${idx})" title="Clique para ver o registro completo e a linha do log na GCP">
        <div class="row-top">
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; min-width:0;">
            <span class="badge ${badgeCls}">${esc(e.mode)}</span>
            <code>${esc(e.action)}</code>
            <span class="code-dim">${esc(e.target_resource)}</span>
          </div>
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;" onclick="event.stopPropagation()">
            <span style="font-size:12px; color:var(--text-3); font-family:var(--font-mono); white-space:nowrap;">${fmtDate(e.executed_at)}</span>
            <button type="button" class="btn btn-sm" onclick="inspectBreakerEvent(${idx})">Ver Linha do Log ↗</button>
          </div>
        </div>
        <div style="margin-top:7px; color:var(--text-2); font-size:13.5px; line-height:1.45;">
          ${esc(e.result_message)}
        </div>
        ${e.trigger_source
          ? `<div style="margin-top:4px; font-size:11.5px; color:var(--text-3); font-family:var(--font-mono);">Gatilho: ${esc(e.trigger_source)}</div>`
          : ""
        }
      </div>`;
    })
    .join("");
}

function renderApisTable(emergencySet = new Set()) {
  if (!STATE?.latest_snapshot) return;
  const activelyBlocked = getActivelyBlockedApis(STATE?.rules || [], STATE?.settings || {});
  const q = (document.getElementById("apiSearchInput").value || "").toLowerCase();
  const apis = STATE.latest_snapshot.payload.apis.apis.filter((a) =>
    a.service.toLowerCase().includes(q)
  );
  const tbody = document.getElementById("apisTableBody");
  tbody.innerHTML = apis
    .map((a) => {
      const isOn = Boolean(a.enabled);
      const isEmerg = emergencySet.has(a.service) || (isOn && activelyBlocked.has(a.service));
      const nextAction = isOn ? "DISABLE_API" : "ENABLE_API";
      return `
      <tr class="${isEmerg ? "row-emergency" : ""}">
        <td>
          <div class="cell-with-icon">
            <span class="tbl-icon">${getApiSvg(a.service)}</span>
            <code>${esc(a.service)}</code>
          </div>
        </td>
        <td>
          ${isEmerg
          ? `<span class="badge badge-fault">EMERGÊNCIA</span>`
          : isOn
            ? `<span class="badge badge-ok">Ligado (ON)</span>`
            : `<span class="badge badge-muted">Desligado (OFF)</span>`
        }
        </td>
        <td><strong>${fmtNum(a.requests_15m)}</strong></td>
        <td style="color:${a.errors_4xx_15m > 50 ? "#EF4444" : "inherit"}">${fmtNum(a.errors_4xx_15m)}</td>
        <td style="color:var(--text-2);">${fmtNum(a.requests_24h)}</td>
        <td>
          ${renderSwitchHtml({
          isOn,
          onClickJs: `promptCircuitSwitch('${nextAction}', '${escJs(a.service)}', '${escJs(a.service)}')`,
          title: isOn ? "Desligar API" : "Ligar API",
        })}
        </td>
      </tr>`;
    })
    .join("");
}

function renderComputeAndBuckets(payload, settings, emergencySet = new Set()) {
  const known = new Set(settings.allowed_known_vms || []);
  const vmsBody = document.getElementById("vmsTableBody");
  const vmsList = payload.compute?.vms || [];
  vmsBody.innerHTML = vmsList.length
    ? vmsList
      .map((v) => {
        const isOn = v.status === "RUNNING";
        const inBase = known.has(v.name);
        const osOk = v.oslogin === "TRUE" || v.oslogin === "INHERITED_TRUE";
        const target = `${v.zone}/${v.name}`;
        const isEmerg = emergencySet.has(v.name) || emergencySet.has(target) || (isOn && (!inBase || v.gpus > 0));
        const nextAction = isOn ? "STOP_VM" : "START_VM";
        return `
      <tr class="${isEmerg ? "row-emergency" : ""}">
        <td>
          <div class="cell-with-icon">
            <span class="tbl-icon">${v.gpus > 0 ? BREAKER_ICONS.vm_gpu : BREAKER_ICONS.vm_server}</span>
            <strong>${esc(v.name)}</strong>
          </div>
        </td>
        <td><code>${esc(v.zone)}</code></td>
        <td>${esc(v.machine_type)} <span style="color:var(--text-2);">(${v.vcpus} vCPUs)</span></td>
        <td>${v.gpus > 0 ? `<span class="badge badge-fault">${v.gpus} GPU</span>` : "0"}</td>
        <td><code>${esc(v.internal_ip)}</code> / <code style="color:var(--text-2);">${esc(v.external_ip || "—")}</code></td>
        <td><span class="badge ${osOk ? "badge-ok" : "badge-muted"}">${osOk ? "OS Login" : "Legado"}</span></td>
        <td><span class="badge ${inBase ? "badge-ok" : "badge-fault"}">${inBase ? "Baseline" : "Não reconhecida"}</span></td>
        <td>
          ${renderSwitchHtml({
          isOn,
          onClickJs: `promptCircuitSwitch('${nextAction}', '${escJs(target)}', 'VM ${escJs(v.name)}')`,
          title: isOn ? "Desligar VM" : "Iniciar VM",
        })}
        </td>
      </tr>`;
      })
      .join("")
    : `<tr><td colspan="8" style="color:var(--text-2);">Nenhuma instância Compute Engine encontrada nesta coleta. Clique em "Atualizar Telemetria" caso a sessão OAuth tenha acabado de renovar.</td></tr>`;

  // Renderiza painel de Snapshots e Trava IAM v2 Deny Policy
  const allowedSnaps = new Set(settings.allowed_known_snapshots || []);
  const allowedScheds = new Set(settings.allowed_snapshot_schedules || []);
  const snapshots = payload.compute?.snapshots || [];
  const snapLock = payload.compute?.snapshot_deny_policy || { locked: false };
  const isSnapOpen = !snapLock.locked;

  const snapHdr = document.getElementById("snapLockHeaderControl");
  if (snapHdr) {
    snapHdr.innerHTML = `
      <div style="display:flex; align-items:center; gap:10px;">
        <span class="badge ${snapLock.locked ? "badge-warn" : "badge-ok"}">
          ${snapLock.locked ? "Geração Manual BLOQUEADA (IAM Deny)" : "Geração Manual LIBERADA"}
        </span>
        ${renderSwitchHtml({
      isOn: isSnapOpen,
      onClickJs: `promptCircuitSwitch('${isSnapOpen ? "LOCK_SNAPSHOT_GENERATION" : "UNLOCK_SNAPSHOT_GENERATION"}', 'global-snapshots', 'Gerador Manual de Snapshots')`,
      title: isSnapOpen ? "Bloquear criação manual de snapshots" : "Liberar criação manual de snapshots",
    })}
      </div>`;
  }

  const snapBody = document.getElementById("snapshotsTableBody");
  if (snapBody) {
    snapBody.innerHTML = snapshots.length
      ? snapshots
        .map((sn) => {
          const isAuto = sn.auto_created && (!allowedScheds.size || allowedScheds.has(sn.schedule_policy));
          const isKnown = allowedSnaps.has(sn.name);
          const isAuth = isAuto || isKnown;
          const clsBadge = isAuto
            ? `<span class="badge badge-ok">Agendado (${esc(sn.schedule_policy || "auto")})</span>`
            : isKnown
              ? `<span class="badge badge-muted">Baseline Autorizado</span>`
              : `<span class="badge badge-warn">WARNING: Não Autorizado</span>`;

          return `
            <tr class="${!isAuth ? "row-warning" : ""}">
              <td>
                <div class="cell-with-icon">
                  <span class="tbl-icon">${BREAKER_ICONS.snapshot_disc}</span>
                  <code>${esc(sn.name)}</code>
                </div>
              </td>
              <td><code>${esc(sn.source_disk || "—")}</code></td>
              <td>${sn.disk_size_gb} GB</td>
              <td>${clsBadge}</td>
              <td style="color:var(--text-2); font-size:13px;">${fmtDate(sn.creation_timestamp)}</td>
              <td>
                <div style="display:flex; gap:6px;">
                  ${!isAuth
              ? `<button class="btn btn-sm btn-emergency" onclick="promptCircuitSwitch('BLOCK_UNAUTHORIZED_SNAPSHOT', '${escJs(sn.name)}', 'Snapshot ${escJs(sn.name)}')">Excluir &amp; Bloquear</button>
                         <button class="btn btn-sm" onclick="authorizeSnapshotByName('${escJs(sn.name)}')">Autorizar</button>`
              : `<span style="color:var(--text-3); font-size:12.5px;">Autorizado</span>`
            }
                </div>
              </td>
            </tr>`;
        })
        .join("")
      : `<tr><td colspan="6" style="color:var(--text-2);">Nenhum snapshot encontrado no projeto.</td></tr>`;
  }

  const allowedPub = new Set(settings.allowed_public_read_buckets || []);
  const bBody = document.getElementById("bucketsTableBody");
  const bucketsList = payload.buckets?.buckets || [];
  bBody.innerHTML = bucketsList.length
    ? bucketsList
      .map((b) => {
        const isLocked = !b.is_public && b.public_access_prevention === "enforced";
        const isEmerg =
          b.public_write ||
          (b.is_public && !allowedPub.has(b.name)) ||
          emergencySet.has(b.name) ||
          emergencySet.has(`gs://${b.name}`);

        let pubBadge = `<span class="badge badge-ok">Privado</span>`;
        if (b.public_write) {
          pubBadge = `<span class="badge badge-fault">ESCRITA PÚBLICA (${esc(b.public_roles.join(", "))})</span>`;
        } else if (b.is_public) {
          pubBadge = allowedPub.has(b.name)
            ? `<span class="badge badge-muted">Leitura Pública Autorizada</span>`
            : `<span class="badge badge-fault">Exposição Não Autorizada</span>`;
        }
        return `
      <tr class="${isEmerg ? "row-emergency" : ""}">
        <td>
          <div class="cell-with-icon">
            <span class="tbl-icon">${BREAKER_ICONS.bucket_vault}</span>
            <code>gs://${esc(b.name)}</code>
          </div>
        </td>
        <td>${esc(b.location)}</td>
        <td><span class="badge ${b.public_access_prevention === "enforced" ? "badge-ok" : "badge-muted"}">${esc(b.public_access_prevention)}</span></td>
        <td style="color:var(--text-2);">${b.uniform_bucket_level_access ? "Uniform" : "ACL Legada"}</td>
        <td>${pubBadge}</td>
        <td>
          ${isEmerg
            ? `<button class="btn btn-sm btn-emergency" onclick="promptCircuitSwitch('CLOSE_BUCKET_PUBLIC', '${escJs(b.name)}', 'Bucket gs://${escJs(b.name)}')">Trancar Emergência</button>`
            : !isLocked
              ? `<button class="btn btn-sm" onclick="promptCircuitSwitch('CLOSE_BUCKET_PUBLIC', '${escJs(b.name)}', 'Bucket gs://${escJs(b.name)}')">Forçar PAP</button>`
              : `<span class="badge badge-ok">Blindado (PAP)</span>`
          }
        </td>
      </tr>`;
      })
      .join("")
    : `<tr><td colspan="6" style="color:var(--text-2);">Nenhum bucket Cloud Storage encontrado nesta coleta.</td></tr>`;
}

function isClientAdminRole(roleStr) {
  const base = String(roleStr || "").split(" ")[0].trim().toLowerCase();
  return base === "roles/owner" || base === "roles/editor" || base.includes("admin");
}

function renderQuotasAndIam(payload, settings = {}) {
  const qBody = document.getElementById("quotasTableBody");
  qBody.innerHTML = payload.quotas_iam.quotas
    .map(
      (q) => `
      <tr>
        <td><strong>${esc(q.label)}</strong></td>
        <td><code>${esc(q.metric)}</code></td>
        <td style="color:var(--text-2);">${esc(q.scope)}</td>
        <td><strong style="font-family:var(--font-mono);">${fmtNum(q.effective)}</strong></td>
        <td style="color:var(--text-3); font-family:var(--font-mono);">${fmtNum(q.default)}</td>
        <td>
          <span class="badge ${q.has_override ? "badge-ok" : "badge-muted"}">
            ${q.has_override ? "Hard Cap Ativo" : "Padrão"}
          </span>
        </td>
      </tr>`
    )
    .join("");

  const rawBaseline = settings?.allowed_sa_roles_baseline || {};
  const baselineMap = new Map(
    Object.entries(rawBaseline).map(([k, v]) => [String(k).toLowerCase(), new Set(v || [])])
  );

  let adminEscalatedCount = 0;
  let otherEscalatedCount = 0;
  const sasWithRoles = [];

  const saBody = document.getElementById("saTableBody");
  saBody.innerHTML = payload.quotas_iam.service_accounts
    .map((s) => {
      const isOn = !s.disabled;
      const isProjSa = s.is_project_sa !== false;
      const nextAction = isOn ? "DISABLE_SA_AND_KEYS" : "ENABLE_SERVICE_ACCOUNT";
      const roles = s.roles || [];
      const baseSet = baselineMap.get(String(s.email).toLowerCase()) || new Set();
      const unauthRoles = roles.filter((r) => !baseSet.has(r));
      const unauthAdmin = unauthRoles.filter((r) => isClientAdminRole(r));
      const unauthOther = unauthRoles.filter((r) => !isClientAdminRole(r));

      if (unauthAdmin.length > 0 && isOn) adminEscalatedCount += 1;
      if (unauthOther.length > 0) otherEscalatedCount += 1;
      if (roles.length > 0) sasWithRoles.push({ email: s.email, roles, unauthAdmin, unauthOther });

      let rolesHtml = `<span style="color:var(--text-3); font-size:12.5px;">Sem roles de projeto</span>`;
      if (roles.length > 0) {
        const pills = roles
          .map((r) => {
            const inBase = baseSet.has(r);
            if (inBase) {
              return `<span class="code-dim" title="Role aprovada na baseline">${esc(r)} ✓</span>`;
            }
            if (isClientAdminRole(r)) {
              return `<span class="badge badge-fault" title="Role ADMIN fora da baseline — desativa a chave!">${esc(r)}</span>`;
            }
            return `<span class="badge badge-warn" title="Role crítica fora da baseline — gera alerta">${esc(r)}</span>`;
          })
          .join(" ");

        const authBtn =
          unauthOther.length > 0 && unauthAdmin.length === 0
            ? `<div style="margin-top:6px;">
                <button class="btn btn-sm" onclick="authorizeSaRolesBaseline('${escJs(s.email)}')">Autorizar na Baseline</button>
              </div>`
            : unauthAdmin.length > 0
              ? `<div style="margin-top:6px;">
                <button class="btn btn-sm btn-emergency" onclick="promptCircuitSwitch('STRIP_SA_ESCALATED_ROLES', '${escJs(s.email)}', 'Roles ADMIN de ${escJs(s.email)}')">Revogar Roles ADMIN</button>
              </div>`
              : "";

        rolesHtml = `<div style="display:flex; gap:5px; flex-wrap:wrap;">${pills}</div>${authBtn}`;
      }

      const activeKeys = s.active_user_managed_keys_count ?? s.user_managed_keys_count ?? 0;
      const totalKeys = s.user_managed_keys_count ?? 0;
      const keysHtml =
        totalKeys === 0
          ? `<span class="badge badge-ok">0 chaves</span>`
          : `<span class="badge ${activeKeys > 0 ? "badge-warn" : "badge-muted"}">${activeKeys} ativa(s) / ${totalKeys} total</span>`;

      const switchHtml = isProjSa
        ? renderSwitchHtml({
          isOn,
          onClickJs: `promptCircuitSwitch('${nextAction}', '${escJs(s.email)}', 'Chave / SA ${escJs(s.email)}')`,
          title: isOn ? "Desativar chave(s) e Service Account" : "Reativar Service Account",
        })
        : unauthRoles.length > 0
          ? `<button class="btn btn-sm btn-emergency" onclick="promptCircuitSwitch('STRIP_SA_ESCALATED_ROLES', '${escJs(s.email)}', 'Roles de ${escJs(s.email)}')">Revogar Roles</button>`
          : `<span class="badge badge-ok">SA Gerenciada (OK)</span>`;

      const rowCls = unauthAdmin.length > 0 && isOn ? "row-emergency" : unauthOther.length > 0 ? "row-warning" : "";

      return `
      <tr class="${rowCls}">
        <td>
          <div class="cell-with-icon">
            <span class="tbl-icon">${BREAKER_ICONS.iam_key}</span>
            <div>
              <code>${esc(s.email)}</code>
              ${!isProjSa ? `<div style="font-size:11px; color:var(--text-3);">SA Gerenciada / Externa</div>` : ""}
            </div>
          </div>
        </td>
        <td>${rolesHtml}</td>
        <td>${keysHtml}</td>
        <td>${switchHtml}</td>
      </tr>`;
    })
    .join("");

  const totalMonitored = (payload.quotas_iam.service_accounts || []).length;
  const hasAnyEscalation = adminEscalatedCount > 0 || otherEscalatedCount > 0;
  document.getElementById("cloudBuildRolesBox").innerHTML = `
    <div class="row-card ${adminEscalatedCount > 0 ? "is-critical" : otherEscalatedCount > 0 ? "is-warning" : ""}">
      <div class="row-top" style="margin-bottom:8px;">
        <strong style="font-size:13.5px;">Vigilância Global de Roles (${totalMonitored} Chaves / SAs)</strong>
        <span class="badge ${adminEscalatedCount > 0 ? "badge-fault" : otherEscalatedCount > 0 ? "badge-warn" : "badge-ok"}">
          ${adminEscalatedCount > 0
      ? `${adminEscalatedCount} Escalada(s) ADMIN`
      : otherEscalatedCount > 0
        ? `${otherEscalatedCount} Role(s) Crítica(s) Nova(s)`
        : "Nenhuma Escalada Detectada"
    }
        </span>
      </div>
      <div style="font-size:12.5px; color:var(--text-2); margin-bottom:10px;">
        Regra ativa para <strong>todas as chaves/SAs</strong>: escalada repentina para roles <strong>ADMIN / Owner / Editor</strong> desativa a chave automaticamente; outras roles críticas disparam alerta imediato.
      </div>
      <div style="display:flex; flex-direction:column; gap:6px;">
        ${sasWithRoles.length
      ? sasWithRoles
        .map(
          (item) => `
                <div style="font-size:12px; display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                  <code>${esc(item.email)}</code> &rarr;
                  ${item.roles.map((r) => `<span class="code-dim">${esc(r)}</span>`).join(" ")}
                </div>`
        )
        .join("")
      : `<span style="color:var(--text-3); font-size:12.5px;">Nenhuma SA possui roles de projeto fora da baseline.</span>`
    }
      </div>
    </div>`;

  document.getElementById("apiKeysTableBody").innerHTML = payload.quotas_iam.api_keys
    .map(
      (k) => `
      <tr>
        <td><strong>${esc(k.display_name)}</strong></td>
        <td>
          ${k.is_unrestricted
          ? `<span class="badge badge-fault">Irrestrita</span>`
          : k.restricted_services.map((s) => `<span class="code-dim" style="margin:2px;">${esc(s)}</span>`).join(" ")
        }
        </td>
        <td style="color:var(--text-3);">${fmtDate(k.create_time)}</td>
      </tr>`
    )
    .join("");
}

function renderRegistryAndAuditLogs(payload) {
  const regBody = document.getElementById("registryTableBody");
  const repos = payload.registry?.repositories || [];
  regBody.innerHTML = repos.length
    ? repos
      .map(
        (r) => `
        <tr>
          <td><strong>${esc(r.name)}</strong> <span class="code-dim">${esc(r.location)}</span></td>
          <td><span class="badge badge-muted">${esc(r.format)}</span></td>
          <td>
            ${(r.recent_images || []).length
            ? r.recent_images
              .slice(0, 3)
              .map(
                (img) =>
                  `<div style="margin-bottom:4px;"><code>${esc(img.uri.split("/").slice(-1)[0])}</code> <span style="font-size:11px; color:var(--text-3);">(${fmtDate(img.update_time)})</span></div>`
              )
              .join("")
            : `<span style="color:var(--text-3);">Sem imagens recentes</span>`
          }
          </td>
          <td style="color:var(--text-3);">${fmtDate(r.update_time)}</td>
        </tr>`
      )
      .join("")
    : `<tr><td colspan="4" style="color:var(--text-3);">Nenhum repositório encontrado.</td></tr>`;

  const logsBody = document.getElementById("auditLogsTableBody");
  const entries = payload.registry?.audit_entries || [];
  logsBody.innerHTML = entries.length
    ? entries
      .map(
        (e, idx) => `
        <tr class="clickable-alert" onclick="inspectAuditLogEntry(${idx})" title="Clique para abrir o JSON completo numerado linha a linha">
          <td style="white-space:nowrap; color:var(--text-2); font-size:13px;">${fmtDate(e.timestamp)}</td>
          <td><code>${esc(e.principal || "sistema")}</code></td>
          <td>
            <strong>${esc(e.service)}</strong><br/>
            <span style="font-size:12.5px; color:var(--text-2);">${esc(e.method)}</span>
          </td>
          <td><span class="code-dim">${esc(e.caller_ip || "internal")}</span></td>
          <td onclick="event.stopPropagation()">
            <div style="display:flex; gap:6px; flex-wrap:wrap;">
              <button type="button" class="btn btn-sm" onclick="inspectAuditLogEntry(${idx})">Ver Linha do Log ↗</button>
              <button type="button" class="btn btn-sm" onclick="askAboutAuditEntry(${idx})">Perguntar à IA</button>
            </div>
          </td>
        </tr>`
      )
      .join("")
    : `<tr><td colspan="5" style="color:var(--text-3);">Sem entradas recentes.</td></tr>`;
}

function _isActionTargetValid(action, resource) {
  const res = String(resource || "").trim();
  if (!action || action === "NONE" || !res) return false;
  if (action === "STOP_VM") {
    const vms = STATE?.latest_snapshot?.payload?.compute?.vms || [];
    return vms.some((v) => v.name === res || `${v.zone}/${v.name}` === res);
  }
  if (action === "DISABLE_API") return res.endsWith(".googleapis.com");
  if (action === "CLOSE_BUCKET_PUBLIC") {
    const bks = STATE?.latest_snapshot?.payload?.buckets?.buckets || [];
    return bks.some((b) => b.name === res || `gs://${b.name}` === res);
  }
  if (["DISABLE_SA_AND_KEYS", "DELETE_SA_USER_KEYS", "DISABLE_SERVICE_ACCOUNT"].includes(action)) {
    return res.includes("@");
  }
  return true;
}

function _resolveFindingIp(f) {
  const explicit = String(f?.caller_ip || "").trim();
  const textIps = `${explicit} ${f?.resource || ""} ${f?.indicator || ""}`.match(/\b(?:\d{1,3}\.){3}\d{1,3}\b/g) || [];
  const matched = [];
  for (const ip of textIps) {
    if (!matched.includes(ip)) matched.push(ip);
  }

  const resLow = String(f?.resource || "").trim().toLowerCase();
  const indTokens = (String(f?.indicator || "").match(/[A-Za-z0-9_.:@/-]{4,}/g) || [])
    .map((t) => t.toLowerCase())
    .filter((t) => !["para", "como", "sobre", "pelo", "pela"].includes(t));

  const entries = STATE?.latest_snapshot?.payload?.registry?.audit_entries || [];
  let internalFallback = "";
  for (const e of entries) {
    const cip = String(e.caller_ip || "").trim();
    if (!cip) continue;
    const blob = `${e.principal || ""} ${e.resource || ""} ${e.service || ""} ${e.method || ""}`.toLowerCase();
    const isHit = (resLow && blob.includes(resLow)) || indTokens.some((tok) => blob.includes(tok));
    if (isHit) {
      if (cip !== "internal" && cip !== "gce-internal-metadata") {
        if (!matched.includes(cip)) matched.push(cip);
      } else if (!internalFallback) {
        internalFallback = cip;
      }
    }
  }

  const vms = STATE?.latest_snapshot?.payload?.compute?.vms || [];
  for (const vm of vms) {
    const vname = String(vm.name || "").toLowerCase();
    if (vname && (resLow === vname || resLow.endsWith(`/${vname}`))) {
      if (vm.external_ip && !matched.some((x) => x.startsWith(vm.external_ip))) {
        matched.push(`${vm.external_ip} (VM ext)`);
      }
      if (vm.internal_ip && !matched.some((x) => x.startsWith(vm.internal_ip))) {
        matched.push(`${vm.internal_ip} (VM int)`);
      }
    }
  }

  if (matched.length > 0) return matched.slice(0, 4).join(", ");
  if (explicit) return explicit;
  return internalFallback;
}

function _resolveAuditObservedIps(audit) {
  const fromStats = audit?.context_stats?.observed_ips;
  if (Array.isArray(fromStats) && fromStats.length > 0) {
    return fromStats;
  }
  const entries = STATE?.latest_snapshot?.payload?.registry?.audit_entries || [];
  const map = new Map();
  for (const e of entries) {
    const ip = String(e.caller_ip || "").trim();
    if (!ip || ip === "internal" || ip === "gce-internal-metadata") continue;
    if (!map.has(ip)) {
      map.set(ip, { ip, principals: new Set(), methods: new Set(), count: 0 });
    }
    const rec = map.get(ip);
    if (e.principal) rec.principals.add(e.principal);
    if (e.method) rec.methods.add(String(e.method).split(".").slice(-1)[0]);
    rec.count += 1;
  }
  return Array.from(map.values())
    .map((r) => ({
      ip: r.ip,
      principals: Array.from(r.principals).slice(0, 3),
      methods: Array.from(r.methods).slice(0, 3),
      count: r.count,
    }))
    .sort((a, b) => b.count - a.count || a.ip.localeCompare(b.ip))
    .slice(0, 12);
}

function renderLlmAuditBox(audits) {
  const latest = audits[0];
  const badgeCls =
    latest.status === "CRITICAL" ? "badge-fault" : latest.status === "NORMAL" ? "badge-ok" : "badge-warn";
  const observedIps = _resolveAuditObservedIps(latest);
  const observedIpsHtml = observedIps.length
    ? `
      <div style="margin-top:10px; padding:9px 12px; background:var(--bg-subtle); border:1px solid var(--border); border-radius:8px; display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        <span style="font-family:var(--font-mono); font-size:11.5px; font-weight:700; color:var(--text-2);">IPs observados nos logs:</span>
        ${observedIps
      .map((item) => {
        const who = (item.principals || []).join(", ");
        const label = who ? `${item.ip} (${who} • ${item.count}x)` : `${item.ip} (${item.count}x)`;
        return `<button type="button" class="btn btn-sm" style="font-family:var(--font-mono); font-size:11.5px; padding:3px 9px;"
              onclick="inspectIpAuditLogs('${escJs(item.ip)}')"
              title="Clique para inspecionar as linhas exatas do Cloud Audit Logs para o IP ${esc(item.ip)}">IP ${esc(label)} ↗</button>`;
      })
      .join("")}
      </div>`
    : "";

  const findingsHtml = (latest.findings || []).length
    ? latest.findings
      .map((f, fIdx) => {
        const canExecute =
          _isActionTargetValid(f.recommended_action, f.resource) &&
          (f.severity === "CRITICAL" || f.severity === "HIGH");
        const resolvedIp = _resolveFindingIp(f);
        const firstCleanIp = resolvedIp
          ? resolvedIp.replace(/\(.*?\)/g, "").split(",")[0].trim()
          : "";
        const isExternalIp =
          Boolean(firstCleanIp) && firstCleanIp !== "internal" && firstCleanIp !== "gce-internal-metadata";
        const ipBadgeHtml = resolvedIp
          ? isExternalIp
            ? `<span class="code-dim" style="border-color:var(--border-strong); color:var(--text-1); font-weight:600; cursor:pointer;"
                  onclick="event.stopPropagation(); inspectIpAuditLogs('${escJs(firstCleanIp)}')"
                  title="Clique para ver os logs brutos deste IP">IP: ${esc(resolvedIp)} ↗</span>`
            : `<span class="code-dim" title="Chamada interna da GCP">IP: ${esc(resolvedIp)}</span>`
          : "";

        return `
        <div class="row-card clickable-alert ${f.severity === "CRITICAL" ? "is-critical" : ""}" style="margin-top:12px;"
          onclick="inspectLlmFindingEvidence(${latest.id}, ${fIdx})"
          title="Clique para consultar o log bruto e a linha exata onde o Gemma 4 leu esta informação">
          <div class="row-top">
            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
              <span class="badge ${f.severity === "CRITICAL" ? "badge-fault" : f.severity === "HIGH" ? "badge-warn" : "badge-muted"}">${esc(f.severity)}</span>
              <strong>${esc(f.category)}</strong>
              <span class="code-dim">${esc(f.resource)}</span>
              ${ipBadgeHtml}
              <span class="inspect-hint">Ver Linha do Log ↗</span>
            </div>
            <div style="display:flex; gap:6px; flex-wrap:wrap;" onclick="event.stopPropagation()">
              <button type="button" class="btn btn-sm" onclick="inspectLlmFindingEvidence(${latest.id}, ${fIdx})">Ver Linha do Log ↗</button>
              <button type="button" class="btn btn-sm" onclick="askAboutLlmFinding(${latest.id}, ${fIdx})">Discutir no Chat</button>
              ${canExecute
            ? `<button class="btn btn-sm btn-emergency" onclick="promptCircuitSwitch('${escJs(f.recommended_action)}', '${escJs(f.resource)}', '${escJs(f.resource)}')">Executar ${esc(f.recommended_action)}</button>`
            : ""
          }
            </div>
          </div>
          <div style="margin-top:6px; color:var(--text-2);">${esc(f.indicator)}</div>
        </div>`;
      })
      .join("")
    : `<div style="margin-top:10px; color:var(--text-2); font-size:13.5px;">Nenhuma anomalia identificada nos repositórios ou na trilha administrativa.</div>`;

  document.getElementById("llmLatestBox").innerHTML = `
    <div class="row-card">
      <div class="row-top" style="margin-bottom:10px;">
        <div style="display:flex; gap:8px; flex-wrap:wrap;">
          <span class="badge ${badgeCls}">${esc(latest.status)} • Score ${latest.risk_score}/100</span>
          <span class="badge badge-muted">Ollama • ${esc(latest.model)}</span>
        </div>
        <span style="font-size:12px; color:var(--text-2); font-family:var(--font-mono);">${fmtDate(latest.audited_at)}</span>
      </div>
      <p style="color:var(--text-1); font-size:14.5px; line-height:1.6;">${esc(latest.summary)}</p>
      ${observedIpsHtml}
      ${findingsHtml}
    </div>`;
}

/* ==========================================================================
   CHAT CONVERSACIONAL COM GEMMA 4 SOBRE OS LOGS & AVALIAÇÃO
   ========================================================================== */
function renderLlmChat(messages) {
  const feed = document.getElementById("llmChatFeed");
  if (!feed) return;
  if (!messages || !messages.length) {
    feed.innerHTML = `
      <div style="color:var(--text-3); font-size:13.5px;">
        Envie uma pergunta abaixo, use os atalhos acima ou clique em <strong>Perguntar à IA</strong> em qualquer linha dos Cloud Audit Logs para investigar um evento específico com o Gemma 4.
      </div>`;
    return;
  }
  feed.innerHTML = messages
    .map(
      (m) => `
      <div class="chat-msg ${m.role === "user" ? "user" : "assistant"}">
        <div class="chat-msg-meta">
          ${m.role === "user" ? "Você" : `Gemma 4 (${esc(m.model || "Ollama")})`} &bull; ${fmtDate(m.created_at)}
        </div>
        <div>${esc(m.content)}</div>
      </div>`
    )
    .join("");
  feed.scrollTop = feed.scrollHeight;
}

async function sendLlmChat(overrideMessage = null) {
  const inp = document.getElementById("llmChatInput");
  const btn = document.getElementById("btnSendChat");
  const feed = document.getElementById("llmChatFeed");
  const msg = (overrideMessage !== null ? overrideMessage : inp.value || "").trim();
  if (!msg) return;
  if (_CHAT_BUSY) {
    showToast("Aguarde a resposta atual do Gemma 4 concluir...", true);
    return;
  }

  if (overrideMessage === null) inp.value = "";
  _CHAT_BUSY = true;
  btn.disabled = true;
  btn.textContent = "Respondendo...";

  const currentMsgs = [...(STATE?.llm_chat || [])];
  currentMsgs.push({
    role: "user",
    content: msg,
    created_at: new Date().toISOString(),
  });
  const liveAssistantMsg = {
    role: "assistant",
    model: STATE?.settings?.llm_model || "Ollama",
    content: "Lendo os Cloud Audit Logs e a avaliação...",
    created_at: new Date().toISOString(),
  };
  currentMsgs.push(liveAssistantMsg);
  renderLlmChat(currentMsgs);

  try {
    const resp = await fetch(`${API_BASE}/api/llm/chat/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: msg }),
    });
    if (!resp.ok || !resp.body) {
      const errText = await resp.text();
      throw new Error(errText || `HTTP ${resp.status}`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let accText = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        if (!line.trim()) continue;
        const pkt = JSON.parse(line);
        if (pkt.error) {
          throw new Error(pkt.error);
        }
        if (pkt.model) {
          liveAssistantMsg.model = pkt.model;
        }
        if (pkt.delta) {
          accText += pkt.delta;
          liveAssistantMsg.content = accText;
          renderLlmChat(currentMsgs);
        }
        if (pkt.done && pkt.messages) {
          if (STATE) STATE.llm_chat = pkt.messages;
          renderLlmChat(pkt.messages);
        }
      }
    }
  } catch (err) {
    showToast(`Falha no chat com Gemma 4: ${err.message}`, true);
    renderLlmChat(STATE?.llm_chat || []);
  } finally {
    _CHAT_BUSY = false;
    btn.disabled = false;
    btn.textContent = "Enviar";
    if (feed) feed.scrollTop = feed.scrollHeight;
  }
}

function askGemmaQuick(question) {
  switchTab("llm");
  const feed = document.getElementById("llmChatFeed");
  if (feed) feed.scrollIntoView({ behavior: "smooth", block: "center" });
  sendLlmChat(question);
}

function askAboutLlmFinding(auditId, findingIdx) {
  const audits = STATE?.llm_audits || [];
  const audit = audits.find((a) => a.id === auditId) || audits[0];
  const f = audit?.findings?.[findingIdx];
  if (!f) return;
  const resolvedIp = _resolveFindingIp(f);
  const ipCtx = resolvedIp ? `, IP observado: ${resolvedIp}` : "";
  const prompt =
    `Explique em detalhes o achado [${f.severity} / ${f.category}] sobre '${f.resource}' ` +
    `(indicador: ${f.indicator}${ipCtx}) e me diga exatamente o que aparece nos Cloud Audit Logs (incluindo o IP de origem) sobre isso e se é legítimo.`;
  askGemmaQuick(prompt);
}

function askAboutAuditEntry(idx) {
  const entries = STATE?.latest_snapshot?.payload?.registry?.audit_entries || [];
  const e = entries[idx];
  if (!e) return;
  const prompt =
    `Analise este evento específico dos Cloud Audit Logs e diga o que ele fez e se é legítimo ou suspeito:\n` +
    `- Horário: ${e.timestamp}\n` +
    `- Principal: ${e.principal || "sistema"}\n` +
    `- Serviço: ${e.service}\n` +
    `- Método: ${e.method}\n` +
    `- Recurso: ${e.resource}\n` +
    `- IP de Origem: ${e.caller_ip || "internal"}`;
  askGemmaQuick(prompt);
}

async function clearLlmChat() {
  await apiFetch("/api/llm/chat/clear", { method: "POST" });
  if (STATE) STATE.llm_chat = [];
  renderLlmChat([]);
  showToast("Histórico de conversa limpo.");
}

function renderRulesAndSettings(rules, settings) {
  document.getElementById("rulesConfigList").innerHTML = rules
    .map(
      (r) => `
      <div class="row-card">
        <div class="row-top">
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
            <span class="badge ${r.severity === "CRITICAL" ? "badge-fault" : r.severity === "WARNING" ? "badge-warn" : "badge-muted"}">${esc(r.severity)}</span>
            <strong>${esc(r.name)}</strong>
            <span class="code-dim">${esc(r.action)}</span>
          </div>
          <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
            ${renderSwitchHtml({
        isOn: Boolean(r.enabled),
        onClickJs: `toggleRuleById('${escJs(r.id)}')`,
        title: r.enabled ? "Desativar relé" : "Ativar relé",
      })}
            <button class="btn btn-sm" onclick="openRuleWizard('${escJs(r.id)}')">Wizard</button>
            <button class="btn btn-sm" onclick="prefillRuleById('${escJs(r.id)}')">JSON</button>
            <button class="btn btn-sm" style="color:#FCA5A5;" onclick="removeRuleById('${escJs(r.id)}')" title="Remover este relé">Excluir</button>
          </div>
        </div>
        <div style="font-size:12px; color:var(--text-2); margin-top:6px;">${esc(r.description)}</div>
        <div style="font-size:11px; color:var(--text-3); margin-top:4px; font-family:var(--font-mono);">
          ${esc(r.id)} &bull; ${esc(JSON.stringify(r.params))}
        </div>
      </div>`
    )
    .join("");

  const activeTag = document.activeElement?.id || "";
  const isEditingRulesTab = document.getElementById("tab-rules")?.classList.contains("active");
  const pwdBadge = document.getElementById("lblSmtpPwdStatus");
  if (pwdBadge) {
    pwdBadge.style.display = settings.smtp_password_configured ? "inline-block" : "none";
  }

  // Não sobrescreve nem apaga campos digitados (como a senha SMTP) durante o auto-refresh de 25s se o usuário estiver na aba Relés & Ajustes!
  if (!window._CFG_FORM_HYDRATED || (!isEditingRulesTab && !activeTag.startsWith("cfg"))) {
    window._CFG_FORM_HYDRATED = true;
    document.getElementById("cfgOllamaUrl").value = settings.ollama_base_url || "http://127.0.0.1:11434";
    document.getElementById("cfgLlmModel").value = settings.llm_model || "gemma4:24b";
    document.getElementById("cfgPollSec").value = settings.poll_interval_seconds || 120;
    document.getElementById("cfgLlmMin").value = settings.llm_interval_minutes || 15;
    document.getElementById("cfgLlmScore").value = settings.llm_auto_trip_score || 85;
    document.getElementById("cfgWebhook").value = settings.webhook_url || "";
    const snd = _effectiveSoundSettings(settings);
    const sndChk = document.getElementById("cfgSoundEnabled");
    if (sndChk) sndChk.checked = Boolean(snd.sound_enabled);
    const sndSev = document.getElementById("cfgSoundMinSeverity");
    if (sndSev) sndSev.value = snd.sound_min_severity || "WARNING";
    const sndVol = document.getElementById("cfgSoundVolume");
    if (sndVol) sndVol.value = snd.sound_volume || 70;
    const sndLbl = document.getElementById("lblSoundVolPct");
    if (sndLbl) sndLbl.textContent = `${snd.sound_volume || 70}%`;
    document.getElementById("cfgEmailEnabled").checked = Boolean(settings.email_enabled);
    document.getElementById("cfgEmailOnAlert").checked = settings.email_on_alert !== false;
    document.getElementById("cfgEmailOnTrip").checked = settings.email_on_breaker_trip !== false;
    document.getElementById("cfgEmailOnUntrip").checked = settings.email_on_breaker_untrip !== false;
    document.getElementById("cfgSmtpHost").value = settings.smtp_host || "smtp.gmail.com";
    document.getElementById("cfgSmtpPort").value = settings.smtp_port || 587;
    document.getElementById("cfgSmtpTls").checked = settings.smtp_use_tls !== false;
    document.getElementById("cfgSmtpUser").value = settings.smtp_username || "";
    document.getElementById("cfgSmtpFrom").value = settings.smtp_from || "";
    document.getElementById("cfgEmailRecipients").value = (settings.email_recipients || []).join(", ");
    document.getElementById("cfgAllowedVms").value = (settings.allowed_known_vms || []).join(", ");
    document.getElementById("cfgForbiddenApis").value = (settings.forbidden_enabled_apis || []).join(", ");
    document.getElementById("cfgAllowedBuckets").value = (settings.allowed_public_read_buckets || []).join(", ");
    const snapEl = document.getElementById("cfgAllowedSnapshots");
    if (snapEl) snapEl.value = (settings.allowed_known_snapshots || []).join(", ");
    const snapPrincEl = document.getElementById("cfgAuthSnapPrincipals");
    if (snapPrincEl) snapPrincEl.value = (settings.authorized_snapshot_principals || []).join(", ");
  }
}

/* ==========================================================================
   MODAL PRÓPRIO DE MANOBRA DE DISJUNTOR (DESARME E REARME BIDIRECIONAL)
   ========================================================================== */
function promptCircuitSwitch(action, target, friendlyLabel) {
  const isReset = ["ENABLE_API", "START_VM", "ENABLE_SERVICE_ACCOUNT", "UNLOCK_SNAPSHOT_GENERATION"].includes(action);

  const descriptions = {
    DISABLE_API: `Irá desligar imediatamente o serviço '${target}' no projeto GCP via Service Usage API, interrompendo novas chamadas.`,
    ENABLE_API: `Irá ligar (habilitar) o serviço '${target}' no projeto GCP, mantendo todos os Hard Caps de cota configurados.`,
    STOP_VM: `Enviará o sinal instances.stop imediatamente para desligar a instância '${target}' no Compute Engine.`,
    START_VM: `Enviará o sinal instances.start para ligar a instância '${target}' no Compute Engine.`,
    LOCK_SNAPSHOT_GENERATION: `Ativará uma política IAM v2 Deny Policy ('cb-deny-unauthorized-snapshots') bloqueando compute.disks.createSnapshot e compute.snapshots.create para qualquer identidade não autorizada (preservando os backups automáticos agendados do Compute Engine).`,
    UNLOCK_SNAPSHOT_GENERATION: `Removerá a trava IAM v2 Deny Policy ('cb-deny-unauthorized-snapshots'), liberando novamente a criação manual de snapshots no projeto.`,
    DELETE_SNAPSHOT: `Excluirá imediatamente o snapshot de disco '${target}' no Compute Engine.`,
    BLOCK_UNAUTHORIZED_SNAPSHOT: `Abortará/excluirá imediatamente o snapshot não autorizado '${target}' E ativará a trava IAM v2 Deny Policy para impedir novas clonagens de disco.`,
    CLOSE_BUCKET_PUBLIC: `Removerá allUsers/allAuthenticatedUsers da política IAM de 'gs://${target}' e aplicará Public Access Prevention = enforced.`,
    DISABLE_SA_AND_KEYS: `Desativará imediatamente todas as chaves JSON USER_MANAGED de '${target}' (keys.disable) E desabilitará a Service Account no IAM (ou revogará as roles ADMIN caso seja uma SA externa/gerenciada).`,
    STRIP_SA_ESCALATED_ROLES: `Removerá da política IAM do projeto as roles escaladas atribuídas a '${target}'.`,
    DISABLE_SERVICE_ACCOUNT: `Desabilitará imediatamente a identidade '${target}', invalidando autenticações em seu nome.`,
    ENABLE_SERVICE_ACCOUNT: `Reabilitará a Service Account '${target}' no IAM do projeto.`,
    DELETE_SA_USER_KEYS: `Excluirá permanentemente todas as chaves JSON USER_MANAGED associadas a '${target}'.`,
    EMERGENCY_LOCKDOWN: `Desligará simultaneamente aiplatform.googleapis.com, generativelanguage.googleapis.com e cloudbuild.googleapis.com no projeto GCP monitorado.`,
  };

  document.getElementById("modalKicker").textContent = isReset
    ? "CONFIRMAR ATIVAÇÃO (ON)"
    : "CONFIRMAR DESLIGAMENTO / BLOQUEIO (OFF)";
  document.getElementById("modalTitle").textContent = `${isReset ? "Ligar" : "Desligar / Bloquear"} — ${friendlyLabel}`;

  document.getElementById("modalTransition").innerHTML = isReset
    ? `<span class="badge badge-muted">Desligado (OFF)</span><span>───►</span><span class="badge badge-ok">Ligado (ON)</span>`
    : `<span class="badge badge-ok">Ligado (ON)</span><span>───►</span><span class="badge badge-fault">Desligado (OFF)</span>`;

  document.getElementById("modalDesc").textContent =
    descriptions[action] || `Executar operação '${action}' no recurso '${target}'.`;

  const confirmBtn = document.getElementById("modalConfirmBtn");
  confirmBtn.className = isReset ? "btn btn-white" : "btn btn-emergency";
  confirmBtn.textContent = isReset ? "Confirmar Ativação (ON)" : "Confirmar Desligamento (OFF)";

  _PENDING_MODAL_ACTION = { action, target };
  confirmBtn.onclick = executePendingModalAction;
  document.getElementById("breakerModal").classList.add("open");
}

function openLockdownModal() {
  promptCircuitSwitch(
    "EMERGENCY_LOCKDOWN",
    "aiplatform+generativelanguage+cloudbuild",
    "Lockdown Geral (Vertex AI + Gemini + Cloud Build)"
  );
}

function closeBreakerModal() {
  document.getElementById("breakerModal").classList.remove("open");
  _PENDING_MODAL_ACTION = null;
}

async function executePendingModalAction() {
  if (!_PENDING_MODAL_ACTION) return;
  const { action, target } = _PENDING_MODAL_ACTION;
  const confirmBtn = document.getElementById("modalConfirmBtn");
  confirmBtn.disabled = true;
  confirmBtn.textContent = "Executando na GCP...";
  try {
    const res = await apiFetch("/api/breaker/manual-trip", {
      method: "POST",
      body: JSON.stringify({ action, target_resource: target }),
    });
    closeBreakerModal();
    showToast(res.message, !res.success);
    await triggerScanNow();
  } catch (err) {
    showToast(`Erro ao operar disjuntor: ${err.message}`, true);
  } finally {
    confirmBtn.disabled = false;
  }
}

/* ==========================================================================
   CONTROLES DE CHAVE GERAL, VARREDURA, REGRAS E CONFIGURAÇÕES
   ========================================================================== */
async function setBreakerMode(mode) {
  if (mode === "ARMED") {
    document.getElementById("modalKicker").textContent = "CHAVE GERAL AUTOMÁTICA";
    document.getElementById("modalTitle").textContent = "Armar Disjuntor Automático";
    document.getElementById("modalTransition").innerHTML =
      `<span class="badge badge-muted">SIMULAÇÃO (DRY-RUN)</span><span>───►</span><span class="badge badge-fault">ARMADO (AUTO-TRIP)</span>`;
    document.getElementById("modalDesc").textContent =
      "No modo ARMADO, qualquer violação crítica detectada pelos relés desligará VMs intrusas, desligará APIs em surto, bloqueará snapshots não autorizados ou trancará buckets automaticamente na GCP.";
    const confirmBtn = document.getElementById("modalConfirmBtn");
    confirmBtn.className = "btn btn-emergency";
    confirmBtn.textContent = "Armar Quadro Geral";
    confirmBtn.onclick = async () => {
      closeBreakerModal();
      await applyBreakerMode("ARMED");
    };
    document.getElementById("breakerModal").classList.add("open");
    return;
  }
  await applyBreakerMode("DRY_RUN");
}

async function applyBreakerMode(mode) {
  await apiFetch("/api/settings", {
    method: "POST",
    body: JSON.stringify({ breaker_mode: mode }),
  });
  showToast(`Chave geral alterada para ${mode}.`);
  await loadDashboard();
}

async function triggerScanNow() {
  const btn = document.getElementById("btnScanNow");
  btn.disabled = true;
  const orig = btn.textContent;
  btn.textContent = "Sincronizando...";
  try {
    const res = await apiFetch("/api/scan/now", { method: "POST" });
    showToast(`Telemetria atualizada (${res.triggered_alerts.length} novo(s) alerta(s)).`);
    await loadDashboard();
  } catch (err) {
    showToast(`Falha na coleta: ${err.message}`, true);
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

async function triggerLlmNow() {
  const btn = document.getElementById("btnLlmNow");
  btn.disabled = true;
  const orig = btn.textContent;
  btn.textContent = "Consultando Gemma 4...";
  try {
    const res = await apiFetch("/api/llm/audit-now", { method: "POST" });
    showToast(`Parecer Gemma 4: ${res.status} (${res.risk_score}/100)`);
    switchTab("llm");
    await loadDashboard();
  } catch (err) {
    showToast(`Falha na auditoria LLM: ${err.message}`, true);
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

async function ackAlert(id) {
  await apiFetch("/api/alerts/ack", {
    method: "POST",
    body: JSON.stringify({ alert_id: id }),
  });
  await loadDashboard();
}

async function ackAllAlerts() {
  await apiFetch("/api/alerts/ack", {
    method: "POST",
    body: JSON.stringify({ alert_id: null }),
  });
  showToast("Todos os alertas foram reconhecidos.");
  await loadDashboard();
}

async function toggleRuleById(ruleId) {
  const rule = (STATE?.rules || []).find((x) => x.id === ruleId);
  if (!rule) return;
  const updated = { ...rule, enabled: !rule.enabled };
  await apiFetch("/api/rules", { method: "POST", body: JSON.stringify(updated) });
  showToast(`Relé '${rule.name}' ${updated.enabled ? "armado (ON)" : "desativado (OFF)"}.`);
  await loadDashboard();
}

function prefillRuleById(ruleId) {
  const r = (STATE?.rules || []).find((x) => x.id === ruleId);
  if (!r) return;
  document.getElementById("newRuleId").value = r.id;
  document.getElementById("newRuleName").value = r.name;
  document.getElementById("newRuleCat").value = r.category;
  document.getElementById("newRuleType").value = r.rule_type;
  document.getElementById("newRuleSev").value = r.severity;
  document.getElementById("newRuleAction").value = r.action;
  document.getElementById("newRuleParams").value = JSON.stringify(r.params, null, 2);
  document.getElementById("newRuleDesc").value = r.description;
  showToast(`Relé '${r.id}' carregado no editor abaixo.`);
}

async function saveCustomRule() {
  try {
    const params = JSON.parse(document.getElementById("newRuleParams").value || "{}");
    const payload = {
      id: document.getElementById("newRuleId").value.trim(),
      name: document.getElementById("newRuleName").value.trim(),
      category: document.getElementById("newRuleCat").value,
      rule_type: document.getElementById("newRuleType").value,
      severity: document.getElementById("newRuleSev").value,
      action: document.getElementById("newRuleAction").value,
      params,
      description: document.getElementById("newRuleDesc").value.trim(),
      enabled: true,
    };
    if (!payload.id || !payload.name) {
      showToast("Preencha o identificador e o título da regra.", true);
      return;
    }
    await apiFetch("/api/rules", { method: "POST", body: JSON.stringify(payload) });
    showToast(`Regra '${payload.name}' salva.`);
    await loadDashboard();
  } catch (err) {
    showToast(`Erro no JSON dos parâmetros ou falha ao salvar: ${err.message}`, true);
  }
}

async function saveGlobalSettings() {
  const splitList = (id) =>
    document
      .getElementById(id)
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);

  const patch = {
    ollama_base_url: document.getElementById("cfgOllamaUrl").value.trim(),
    llm_model: document.getElementById("cfgLlmModel").value.trim(),
    poll_interval_seconds: Number(document.getElementById("cfgPollSec").value) || 120,
    llm_interval_minutes: Number(document.getElementById("cfgLlmMin").value) || 15,
    llm_auto_trip_score: Number(document.getElementById("cfgLlmScore").value) || 85,
    webhook_url: document.getElementById("cfgWebhook").value.trim(),
    sound_enabled: document.getElementById("cfgSoundEnabled")
      ? document.getElementById("cfgSoundEnabled").checked
      : true,
    sound_min_severity: document.getElementById("cfgSoundMinSeverity")
      ? document.getElementById("cfgSoundMinSeverity").value
      : "WARNING",
    sound_volume: document.getElementById("cfgSoundVolume")
      ? Number(document.getElementById("cfgSoundVolume").value) || 70
      : 70,
    email_enabled: document.getElementById("cfgEmailEnabled").checked,
    email_on_alert: document.getElementById("cfgEmailOnAlert").checked,
    email_on_breaker_trip: document.getElementById("cfgEmailOnTrip").checked,
    email_on_breaker_untrip: document.getElementById("cfgEmailOnUntrip").checked,
    smtp_host: document.getElementById("cfgSmtpHost").value.trim(),
    smtp_port: Number(document.getElementById("cfgSmtpPort").value) || 587,
    smtp_use_tls: document.getElementById("cfgSmtpTls").checked,
    smtp_username: document.getElementById("cfgSmtpUser").value.trim(),
    smtp_password: document.getElementById("cfgSmtpPassword").value,
    smtp_from: document.getElementById("cfgSmtpFrom").value.trim(),
    email_recipients: splitList("cfgEmailRecipients"),
    allowed_known_vms: splitList("cfgAllowedVms"),
    forbidden_enabled_apis: splitList("cfgForbiddenApis"),
    allowed_public_read_buckets: splitList("cfgAllowedBuckets"),
    allowed_known_snapshots: document.getElementById("cfgAllowedSnapshots") ? splitList("cfgAllowedSnapshots") : undefined,
    authorized_snapshot_principals: document.getElementById("cfgAuthSnapPrincipals") ? splitList("cfgAuthSnapPrincipals") : undefined,
  };
  _saveLocalSoundPrefs({
    sound_enabled: patch.sound_enabled,
    sound_min_severity: patch.sound_min_severity,
    sound_volume: patch.sound_volume,
  });
  await apiFetch("/api/settings", { method: "POST", body: JSON.stringify(patch) });
  document.getElementById("cfgSmtpPassword").value = "";
  window._CFG_FORM_HYDRATED = false;
  showToast("Parâmetros salvos.");
  await loadDashboard();
}

function applySmtpPreset(host, port, tls) {
  document.getElementById("cfgSmtpHost").value = host;
  document.getElementById("cfgSmtpPort").value = port;
  document.getElementById("cfgSmtpTls").checked = Boolean(tls);
  showToast(`Preset SMTP aplicado (${host}:${port}).`);
}

async function sendTestEmailNow() {
  const btn = document.getElementById("btnTestEmail");
  btn.disabled = true;
  const orig = btn.textContent;
  btn.textContent = "Enviando teste...";
  try {
    const draft = {
      smtp_host: document.getElementById("cfgSmtpHost").value.trim(),
      smtp_port: Number(document.getElementById("cfgSmtpPort").value) || 587,
      smtp_use_tls: document.getElementById("cfgSmtpTls").checked,
      smtp_username: document.getElementById("cfgSmtpUser").value.trim(),
      smtp_password: document.getElementById("cfgSmtpPassword").value,
      smtp_from: document.getElementById("cfgSmtpFrom").value.trim(),
      email_recipients: document
        .getElementById("cfgEmailRecipients")
        .value.split(",")
        .map((s) => s.trim())
        .filter(Boolean),
    };
    const res = await apiFetch("/api/notifications/test-email", {
      method: "POST",
      body: JSON.stringify(draft),
    });
    showToast(res.message, !res.success);
  } catch (err) {
    showToast(`Erro no teste de e-mail: ${err.message}`, true);
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

async function authorizeSaRolesBaseline(saEmail) {
  const sas = STATE?.latest_snapshot?.payload?.quotas_iam?.service_accounts || [];
  const found = sas.find((x) => x.email === saEmail);
  if (!found) return;
  const curBase = { ...(STATE?.settings?.allowed_sa_roles_baseline || {}) };
  curBase[saEmail] = found.roles || [];
  await apiFetch("/api/settings", {
    method: "POST",
    body: JSON.stringify({ allowed_sa_roles_baseline: curBase }),
  });
  showToast(`Roles atuais de '${saEmail}' aprovadas na baseline.`);
  await loadDashboard();
}

async function authorizeSnapshotByName(snapName) {
  const cur = new Set(STATE?.settings?.allowed_known_snapshots || []);
  cur.add(snapName);
  await apiFetch("/api/settings", {
    method: "POST",
    body: JSON.stringify({ allowed_known_snapshots: Array.from(cur) }),
  });
  showToast(`Snapshot '${snapName}' adicionado à lista autorizada.`);
  await loadDashboard();
}

async function quickAuthorizeSnapshotOrPrincipal() {
  const inp = document.getElementById("quickAuthSnapInput");
  const val = (inp?.value || "").trim();
  if (!val) {
    showToast("Informe o nome do snapshot ou o e-mail da identidade a autorizar.", true);
    return;
  }
  if (val.includes("@")) {
    const cur = new Set(STATE?.settings?.authorized_snapshot_principals || []);
    cur.add(val);
    await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({ authorized_snapshot_principals: Array.from(cur) }),
    });
    showToast(`Identidade '${val}' autorizada a criar snapshots manuais.`);
  } else {
    await authorizeSnapshotByName(val);
  }
  inp.value = "";
}

async function removeRuleById(ruleId) {
  const r = (STATE?.rules || []).find((x) => x.id === ruleId);
  if (!r) return;
  if (!window.confirm(`Deseja realmente excluir o relé '${r.name}' (${r.id})?`)) return;
  await apiFetch(`/api/rules/${encodeURIComponent(ruleId)}`, { method: "DELETE" });
  showToast(`Relé '${r.name}' removido.`);
  await loadDashboard();
}

async function adoptCurrentProjectBaseline() {
  try {
    const res = await apiFetch("/api/settings/adopt-baseline", { method: "POST" });
    window._CFG_FORM_HYDRATED = false;
    const a = res.adopted || {};
    showToast(
      `Baseline importada do projeto: ${a.vms || 0} VMs, ${a.manual_snapshots || 0} snapshots e ${a.service_accounts_with_roles || 0} SAs com roles.`
    );
    await loadDashboard();
    if (document.getElementById("ruleWizardModal")?.classList.contains("open")) {
      renderRuleWizard();
    }
  } catch (err) {
    showToast(`Falha ao importar baseline: ${err.message}`, true);
  }
}

/* ==========================================================================
   WIZARD INTERATIVO DE 4 PASSOS PARA CRIAÇÃO E EDIÇÃO DE RELÉS
   ========================================================================== */
const WIZ_CATEGORIES = [
  {
    id: "APIS",
    title: "APIs & Consumo (Anti-LLM-Jacking)",
    desc: "Limitar requisições em 15 min, detectar tempestades de erros 4xx/403 ou bloquear ativação de APIs.",
  },
  {
    id: "IAM",
    title: "Chaves, Service Accounts & Roles IAM",
    desc: "Detectar escalada repentina para roles ADMIN (desativando a chave) ou alertar outras roles sensíveis.",
  },
  {
    id: "VMS",
    title: "Compute Engine VMs & Firewall VPC",
    desc: "Desligar VMs fora da baseline ou com GPU anexada e bloquear portas críticas abertas para 0.0.0.0/0.",
  },
  {
    id: "SNAPSHOTS",
    title: "Snapshots & Clonagem de Discos",
    desc: "Bloquear snapshots manuais não autorizados com trava IAM v2 Deny Policy preservando backups agendados.",
  },
  {
    id: "BUCKETS",
    title: "Buckets Cloud Storage (GCS)",
    desc: "Trancar buckets com escrita anônima (allUsers) ou leitura pública fora da lista permitida.",
  },
  {
    id: "QUOTAS",
    title: "Tetos Financeiros de Cota (Hard Caps)",
    desc: "Garantir que limites máximos de vCPUs, GPUs, BigQuery e IA não sejam removidos ou elevados.",
  },
];

const WIZ_RULE_TYPES = {
  api_requests_15m_gt: {
    category: "APIS",
    title: "Limite de Requisições em API(s) Específica(s) (15 min)",
    desc: "Dispara quando uma API selecionada (ex.: Vertex AI, Gemini, Storage, BigQuery) ultrapassa X chamadas em 15 min.",
    defaultSev: "CRITICAL",
    defaultAction: "DISABLE_API",
    defaultParams: () => ({ services: ["aiplatform.googleapis.com"], max_requests_15m: 1500 }),
  },
  forbidden_api_enabled: {
    category: "APIS",
    title: "Bloquear Ativação de API(s) Proibida(s)",
    desc: "Dispara imediatamente se uma API que deveria permanecer desligada aparecer como ENABLED no projeto.",
    defaultSev: "CRITICAL",
    defaultAction: "DISABLE_API",
    defaultParams: () => ({ services: ["deploymentmanager.googleapis.com"] }),
  },
  api_4xx_15m_gt: {
    category: "APIS",
    title: "Tempestade de Erros 4xx/403 (Enumeração de Chaves)",
    desc: "Detecta quando alguém testa credenciais vazadas gerando muitas respostas 401/403/404 em 15 minutos.",
    defaultSev: "HIGH",
    defaultAction: "ALERT_ONLY",
    defaultParams: () => ({ max_4xx_15m: 250 }),
  },
  any_api_requests_15m_gt: {
    category: "APIS",
    title: "Teto Global para Qualquer API do Projeto (15 min)",
    desc: "Alerta caso qualquer API habilitada ultrapasse um volume global de segurança em 15 minutos.",
    defaultSev: "HIGH",
    defaultAction: "ALERT_ONLY",
    defaultParams: () => ({ max_requests_15m: 15000 }),
  },
  iam_sudden_admin_role_escalation: {
    category: "IAM",
    title: "Escalada Repentina para Role ADMIN (Todas as Chaves / SAs)",
    desc: "Monitora todas as Service Accounts/chaves: se receberem roles *.admin, Owner ou Editor, desativa a chave!",
    defaultSev: "CRITICAL",
    defaultAction: "DISABLE_SA_AND_KEYS",
    defaultParams: () => ({ admin_keywords: ["admin"], admin_exact_roles: ["roles/owner", "roles/editor"] }),
  },
  iam_sudden_critical_role_escalation: {
    category: "IAM",
    title: "Escalada Repentina para Outras Roles Sensíveis (Todas as Chaves / SAs)",
    desc: "Detecta qualquer nova role fora da baseline (ex.: TokenCreator, actAs, SecretAccessor) e gera alerta.",
    defaultSev: "CRITICAL",
    defaultAction: "ALERT_ONLY",
    defaultParams: () => ({ admin_keywords: ["admin"], admin_exact_roles: ["roles/owner", "roles/editor"] }),
  },
  sa_user_keys_gt: {
    category: "IAM",
    title: "Limite de Chaves JSON Estáticas (USER_MANAGED) por SA",
    desc: "Dispara caso alguma Service Account possua mais chaves JSON estáticas que o limite permitido (recomendado: 0).",
    defaultSev: "HIGH",
    defaultAction: "DELETE_SA_USER_KEYS",
    defaultParams: () => ({ max_keys: 0 }),
  },
  unknown_vm_running: {
    category: "VMS",
    title: "Máquina Virtual em Execução Fora da Baseline",
    desc: "Detecta qualquer VM RUNNING cujo nome não esteja na lista de VMs conhecidas do projeto.",
    defaultSev: "CRITICAL",
    defaultAction: "STOP_VM",
    defaultParams: () => ({}),
  },
  vm_has_gpu: {
    category: "VMS",
    title: "Máquina Virtual Compute Engine com GPU Anexada",
    desc: "Detecta instâncias GCE rodando com aceleradores GPU para bloquear mineração ou gastos não autorizados.",
    defaultSev: "CRITICAL",
    defaultAction: "STOP_VM",
    defaultParams: () => ({}),
  },
  dangerous_firewall_rule: {
    category: "VMS",
    title: "Firewall VPC Expondo Portas Críticas para 0.0.0.0/0",
    desc: "Detecta regras INGRESS abertas para toda a internet em IPProtocol=all ou portas de banco/administração.",
    defaultSev: "CRITICAL",
    defaultAction: "DISABLE_FIREWALL_RULE",
    defaultParams: () => ({ blocked_public_ports: ["5432", "3306", "6379", "27017", "3389"] }),
  },
  unauthorized_snapshot_created: {
    category: "SNAPSHOTS",
    title: "Geração Manual de Snapshot Não Autorizado",
    desc: "Detecta snapshots criados fora das políticas automáticas de backup para impedir exfiltração por clone de disco.",
    defaultSev: "WARNING",
    defaultAction: "BLOCK_UNAUTHORIZED_SNAPSHOT",
    defaultParams: () => ({ allow_auto_scheduled: true }),
  },
  bucket_public_write: {
    category: "BUCKETS",
    title: "Bucket Cloud Storage com Escrita Pública Anônima",
    desc: "Dispara imediatamente se allUsers ou allAuthenticatedUsers receberem permissão de escrita/admin em um bucket.",
    defaultSev: "CRITICAL",
    defaultAction: "CLOSE_BUCKET_PUBLIC",
    defaultParams: () => ({}),
  },
  bucket_unauthorized_public_read: {
    category: "BUCKETS",
    title: "Bucket Cloud Storage Público Fora da Lista Autorizada",
    desc: "Detecta buckets com leitura pública que não constam na lista de buckets públicos intencionais do projeto.",
    defaultSev: "HIGH",
    defaultAction: "CLOSE_BUCKET_PUBLIC",
    defaultParams: () => ({}),
  },
  critical_quota_drift: {
    category: "QUOTAS",
    title: "Guardião de Tetos de Cota (Hard Caps)",
    desc: "Monitora os limites máximos de cota e reaplica o override caso alguém remova ou aumente o teto.",
    defaultSev: "CRITICAL",
    defaultAction: "REAPPLY_QUOTA_CAP",
    defaultParams: () => ({
      max_gce_cpus: 64,
      max_gce_gpus: 0,
      max_bq_daily_mib: 10240,
      max_vertex_usc1_rpm: 6000,
      max_gemini_daily_rpd: 5000,
    }),
  },
};

const WIZ_ACTIONS_BY_CAT = {
  APIS: [
    { id: "DISABLE_API", title: "Desligar a API Automaticamente (DISABLE_API)", desc: "Corta o serviço na GCP via Service Usage API quando o quadro estiver ARMADO." },
    { id: "ALERT_ONLY", title: "Apenas Alertar (ALERT_ONLY)", desc: "Dispara alerta no painel e Webhook sem desligar a API." },
  ],
  IAM: [
    { id: "DISABLE_SA_AND_KEYS", title: "Desativar Chave(s) + Service Account (DISABLE_SA_AND_KEYS)", desc: "Desativa todas as chaves USER_MANAGED e bloqueia a SA (ou revoga roles ADMIN em SAs externas)." },
    { id: "STRIP_SA_ESCALATED_ROLES", title: "Remover Apenas as Roles Escaladas (STRIP_SA_ESCALATED_ROLES)", desc: "Mantém a SA ligada, mas remove da política IAM as roles não autorizadas." },
    { id: "DELETE_SA_USER_KEYS", title: "Excluir Chaves JSON Estáticas (DELETE_SA_USER_KEYS)", desc: "Apaga permanentemente chaves USER_MANAGED da Service Account." },
    { id: "ALERT_ONLY", title: "Apenas Alertar (ALERT_ONLY)", desc: "Ideal para roles sensíveis não-ADMIN: alerta para revisão humana sem derrubar a chave." },
  ],
  VMS: [
    { id: "STOP_VM", title: "Desligar a VM Imediatamente (STOP_VM)", desc: "Envia instances.stop no Compute Engine para interromper a máquina virtual." },
    { id: "DISABLE_FIREWALL_RULE", title: "Desabilitar Regra de Firewall (DISABLE_FIREWALL_RULE)", desc: "Marca a regra VPC perigosa como disabled=true imediatamente." },
    { id: "ALERT_ONLY", title: "Apenas Alertar (ALERT_ONLY)", desc: "Registra a emergência sem desligar recursos automaticamente." },
  ],
  SNAPSHOTS: [
    { id: "BLOCK_UNAUTHORIZED_SNAPSHOT", title: "Excluir Snapshot + Ativar Trava IAM Deny (BLOCK_UNAUTHORIZED_SNAPSHOT)", desc: "Apaga o snapshot não autorizado e bloqueia novas criações manuais via IAM v2 Deny Policy." },
    { id: "LOCK_SNAPSHOT_GENERATION", title: "Apenas Ativar Trava IAM Deny (LOCK_SNAPSHOT_GENERATION)", desc: "Bloqueia futuras criações manuais mantendo o snapshot existente." },
    { id: "ALERT_ONLY", title: "Apenas Alertar (ALERT_ONLY)", desc: "Gera WARNING sem excluir ou travar." },
  ],
  BUCKETS: [
    { id: "CLOSE_BUCKET_PUBLIC", title: "Trancar Bucket + Forçar PAP (CLOSE_BUCKET_PUBLIC)", desc: "Remove allUsers/allAuthenticatedUsers e aplica Public Access Prevention = enforced." },
    { id: "ALERT_ONLY", title: "Apenas Alertar (ALERT_ONLY)", desc: "Apenas notifica a exposição sem alterar a política IAM do bucket." },
  ],
  QUOTAS: [
    { id: "REAPPLY_QUOTA_CAP", title: "Reaplicar Teto de Cota Automaticamente (REAPPLY_QUOTA_CAP)", desc: "Restaura o Consumer Quota Override via Service Usage API." },
    { id: "ALERT_ONLY", title: "Apenas Alertar (ALERT_ONLY)", desc: "Notifica a alteração de cota sem sobrescrever." },
  ],
};

const WIZ_PRESETS = [
  {
    label: "Proteger API contra Pico de Uso",
    category: "APIS",
    rule_type: "api_requests_15m_gt",
    severity: "CRITICAL",
    action: "DISABLE_API",
    params: { services: ["storage.googleapis.com"], max_requests_15m: 3000 },
  },
  {
    label: "Bloquear Ativação de uma API",
    category: "APIS",
    rule_type: "forbidden_api_enabled",
    severity: "CRITICAL",
    action: "DISABLE_API",
    params: { services: ["deploymentmanager.googleapis.com"] },
  },
  {
    label: "Desativar Chave em Escalada ADMIN",
    category: "IAM",
    rule_type: "iam_sudden_admin_role_escalation",
    severity: "CRITICAL",
    action: "DISABLE_SA_AND_KEYS",
    params: { admin_keywords: ["admin"], admin_exact_roles: ["roles/owner", "roles/editor"] },
  },
  {
    label: "Alertar Outras Roles Sensíveis em SAs",
    category: "IAM",
    rule_type: "iam_sudden_critical_role_escalation",
    severity: "CRITICAL",
    action: "ALERT_ONLY",
    params: { admin_keywords: ["admin"], admin_exact_roles: ["roles/owner", "roles/editor"] },
  },
  {
    label: "Fechar Portas Abertas no Firewall",
    category: "VMS",
    rule_type: "dangerous_firewall_rule",
    severity: "CRITICAL",
    action: "DISABLE_FIREWALL_RULE",
    params: { blocked_public_ports: ["22", "3389", "5432", "3306", "6379", "27017"] },
  },
  {
    label: "Bloquear Snapshots Não Autorizados",
    category: "SNAPSHOTS",
    rule_type: "unauthorized_snapshot_created",
    severity: "WARNING",
    action: "BLOCK_UNAUTHORIZED_SNAPSHOT",
    params: { allow_auto_scheduled: true },
  },
];

let _WIZ = {
  step: 1,
  isEdit: false,
  id: "",
  name: "",
  description: "",
  category: "APIS",
  rule_type: "api_requests_15m_gt",
  severity: "CRITICAL",
  action: "DISABLE_API",
  enabled: true,
  params: { services: ["storage.googleapis.com"], max_requests_15m: 3000 },
  customTitleTouched: false,
};

function _wizAutoDraftMeta() {
  if (_WIZ.isEdit || _WIZ.customTitleTouched) return;
  const rt = _WIZ.rule_type;
  const p = _WIZ.params || {};
  const svcs = (p.services || []).join(", ");
  const firstSlug = ((p.services || [])[0] || rt).replace(".googleapis.com", "").replace(/[^a-z0-9]+/gi, "_").toLowerCase();

  if (rt === "api_requests_15m_gt") {
    _WIZ.name = `Surto de Consumo — ${svcs || "API"}`;
    _WIZ.description = `Dispara caso ${svcs || "a API selecionada"} ultrapasse ${fmtNum(p.max_requests_15m || 1500)} requisições em 15 minutos.`;
    _WIZ.id = `rule_api_spike_${firstSlug}`;
  } else if (rt === "forbidden_api_enabled") {
    _WIZ.name = `Ativação Não Autorizada — ${svcs || "API Bloqueada"}`;
    _WIZ.description = `Monitora ${svcs || "as APIs indicadas"} e aciona resposta caso o serviço apareça habilitado (ENABLED).`;
    _WIZ.id = `rule_forbidden_${firstSlug}`;
  } else {
    const meta = WIZ_RULE_TYPES[rt];
    _WIZ.name = meta ? meta.title : "Novo Relé Customizado";
    _WIZ.description = meta ? meta.desc : "";
    _WIZ.id = `rule_custom_${rt}`;
  }
}

function _wizHumanSummary() {
  const rt = _WIZ.rule_type;
  const p = _WIZ.params || {};
  if (rt === "api_requests_15m_gt") {
    return `Quando [${(p.services || []).join(", ") || "nenhuma API selecionada"}] ultrapassar ${fmtNum(p.max_requests_15m || 0)} requisições em 15 minutos.`;
  }
  if (rt === "forbidden_api_enabled") {
    const svcs = (p.services || []).join(", ");
    return svcs
      ? `Sempre que [${svcs}] for detectada com estado ENABLED no projeto.`
      : `Sempre que qualquer API da lista global de bloqueio for detectada como ENABLED.`;
  }
  if (rt === "api_4xx_15m_gt") {
    return `Quando qualquer API acumular mais de ${fmtNum(p.max_4xx_15m || 250)} erros HTTP 4xx/403 em 15 minutos.`;
  }
  if (rt === "any_api_requests_15m_gt") {
    return `Quando qualquer API individual ultrapassar ${fmtNum(p.max_requests_15m || 15000)} requisições em 15 minutos.`;
  }
  if (rt === "iam_sudden_admin_role_escalation") {
    return `Quando qualquer chave/Service Account receber repentinamente uma role contendo [${(p.admin_keywords || ["admin"]).join(", ")}] ou igual a [${(p.admin_exact_roles || []).join(", ")}] fora da baseline.`;
  }
  if (rt === "iam_sudden_critical_role_escalation") {
    return `Quando qualquer chave/Service Account receber repentinamente outras roles sensíveis fora da baseline aprovada.`;
  }
  if (rt === "sa_user_keys_gt") {
    return `Quando qualquer Service Account tiver mais de ${p.max_keys ?? 0} chave(s) JSON USER_MANAGED.`;
  }
  if (rt === "dangerous_firewall_rule") {
    return `Quando uma regra VPC INGRESS estiver aberta para 0.0.0.0/0 em IPProtocol=ALL ou nas portas [${(p.blocked_public_ports || []).join(", ")}].`;
  }
  if (rt === "unauthorized_snapshot_created") {
    return `Quando surgir um snapshot de disco fora da lista conhecida${p.allow_auto_scheduled !== false ? " (permitindo backups automáticos agendados)" : ""}.`;
  }
  const meta = WIZ_RULE_TYPES[rt];
  return meta ? meta.desc : rt;
}

function openRuleWizard(existingRuleId = null) {
  if (existingRuleId) {
    const found = (STATE?.rules || []).find((x) => x.id === existingRuleId);
    if (found) {
      _WIZ = {
        step: 2,
        isEdit: true,
        id: found.id,
        name: found.name,
        description: found.description || "",
        category: found.category,
        rule_type: found.rule_type,
        severity: found.severity,
        action: found.action,
        enabled: Boolean(found.enabled),
        params: JSON.parse(JSON.stringify(found.params || {})),
        customTitleTouched: true,
      };
    }
  } else {
    _WIZ = {
      step: 1,
      isEdit: false,
      id: "rule_api_spike_storage",
      name: "Surto de Consumo — storage.googleapis.com",
      description: "Dispara caso storage.googleapis.com ultrapasse 3.000 requisições em 15 minutos.",
      category: "APIS",
      rule_type: "api_requests_15m_gt",
      severity: "CRITICAL",
      action: "DISABLE_API",
      enabled: true,
      params: { services: ["storage.googleapis.com"], max_requests_15m: 3000 },
      customTitleTouched: false,
    };
  }
  document.getElementById("wizTitle").textContent = _WIZ.isEdit
    ? `Editar Relé — ${_WIZ.name}`
    : "Criar Novo Relé de Proteção (Passo a Passo)";
  document.getElementById("ruleWizardModal").classList.add("open");
  renderRuleWizard();
}

function closeRuleWizard() {
  document.getElementById("ruleWizardModal")?.classList.remove("open");
}

function wizGoStep(n) {
  if (n < 1 || n > 4) return;
  _WIZ.step = n;
  if (n === 4) _wizAutoDraftMeta();
  renderRuleWizard();
}

function wizApplyPreset(idx) {
  const pr = WIZ_PRESETS[idx];
  if (!pr) return;
  _WIZ.category = pr.category;
  _WIZ.rule_type = pr.rule_type;
  _WIZ.severity = pr.severity;
  _WIZ.action = pr.action;
  _WIZ.params = JSON.parse(JSON.stringify(pr.params));
  _WIZ.customTitleTouched = false;
  _wizAutoDraftMeta();
  _WIZ.step = 2;
  renderRuleWizard();
}

function wizSelectCategory(catId) {
  _WIZ.category = catId;
  const firstType = Object.entries(WIZ_RULE_TYPES).find(([, v]) => v.category === catId);
  if (firstType) {
    const [rtKey, rtMeta] = firstType;
    _WIZ.rule_type = rtKey;
    _WIZ.severity = rtMeta.defaultSev;
    _WIZ.action = rtMeta.defaultAction;
    _WIZ.params = rtMeta.defaultParams();
    _WIZ.customTitleTouched = false;
    _wizAutoDraftMeta();
  }
  _WIZ.step = 2;
  renderRuleWizard();
}

function wizSelectRuleType(rtKey) {
  const meta = WIZ_RULE_TYPES[rtKey];
  if (!meta) return;
  _WIZ.rule_type = rtKey;
  _WIZ.category = meta.category;
  if (!_WIZ.isEdit) {
    _WIZ.severity = meta.defaultSev;
    _WIZ.action = meta.defaultAction;
    _WIZ.params = meta.defaultParams();
    _wizAutoDraftMeta();
  }
  renderRuleWizard();
}

function wizToggleServiceChip(svc) {
  const cur = new Set(_WIZ.params.services || []);
  if (cur.has(svc)) cur.delete(svc);
  else cur.add(svc);
  _WIZ.params.services = Array.from(cur);
  const inp = document.getElementById("wizServicesInput");
  if (inp) inp.value = _WIZ.params.services.join(", ");
  _wizAutoDraftMeta();
  renderRuleWizard();
}

function wizTogglePortChip(port) {
  const cur = new Set((_WIZ.params.blocked_public_ports || []).map(String));
  if (cur.has(port)) cur.delete(port);
  else cur.add(port);
  _WIZ.params.blocked_public_ports = Array.from(cur);
  renderRuleWizard();
}

function _renderWizParamsForm() {
  const rt = _WIZ.rule_type;
  const p = _WIZ.params || {};
  const liveApis = (STATE?.latest_snapshot?.payload?.apis?.apis || []).slice(0, 12);
  const commonServices = Array.from(
    new Set([
      "aiplatform.googleapis.com",
      "generativelanguage.googleapis.com",
      "cloudbuild.googleapis.com",
      "storage.googleapis.com",
      "bigquery.googleapis.com",
      "compute.googleapis.com",
      "run.googleapis.com",
      "deploymentmanager.googleapis.com",
      ...liveApis.map((a) => a.service),
    ])
  );

  if (rt === "api_requests_15m_gt" || rt === "forbidden_api_enabled") {
    const selectedSet = new Set(p.services || []);
    return `
      <div class="form-group" style="margin-top:14px;">
        <label>1. Escolha ou digite a(s) API(s) alvo (separadas por vírgula)</label>
        <input type="text" id="wizServicesInput" value="${esc((p.services || []).join(", "))}"
          placeholder="ex.: storage.googleapis.com, aiplatform.googleapis.com"
          oninput="_WIZ.params.services = this.value.split(',').map(s=>s.trim()).filter(Boolean); _wizAutoDraftMeta();" />
        <div class="wiz-chip-row">
          ${commonServices
        .map((svc) => {
          const live = liveApis.find((a) => a.service === svc);
          const sub = live ? ` (${fmtNum(live.requests_15m)}/15m)` : "";
          return `<button type="button" class="wiz-chip ${selectedSet.has(svc) ? "is-selected" : ""}" onclick="wizToggleServiceChip('${escJs(svc)}')">${esc(svc)}${esc(sub)}</button>`;
        })
        .join("")}
        </div>
      </div>
      ${rt === "api_requests_15m_gt"
        ? `<div class="form-group" style="margin-top:14px;">
              <label>2. Limite máximo de requisições em 15 minutos</label>
              <input type="number" min="1" value="${Number(p.max_requests_15m || 1500)}"
                oninput="_WIZ.params.max_requests_15m = Number(this.value) || 100; _wizAutoDraftMeta();" />
              <div class="wiz-chip-row">
                ${[100, 500, 1500, 5000, 15000]
          .map(
            (val) =>
              `<button type="button" class="wiz-chip ${Number(p.max_requests_15m) === val ? "is-selected" : ""}" onclick="_WIZ.params.max_requests_15m=${val}; _wizAutoDraftMeta(); renderRuleWizard();">${fmtNum(val)} req / 15m</button>`
          )
          .join("")}
              </div>
            </div>`
        : ""
      }`;
  }

  if (rt === "any_api_requests_15m_gt") {
    return `
      <div class="form-group" style="margin-top:14px;">
        <label>Teto global de requisições em 15 minutos (para qualquer API)</label>
        <input type="number" min="50" value="${Number(p.max_requests_15m || 15000)}"
          oninput="_WIZ.params.max_requests_15m = Number(this.value) || 1000;" />
        <div class="wiz-chip-row">
          ${[3000, 10000, 15000, 50000]
        .map(
          (val) =>
            `<button type="button" class="wiz-chip ${Number(p.max_requests_15m) === val ? "is-selected" : ""}" onclick="_WIZ.params.max_requests_15m=${val}; renderRuleWizard();">${fmtNum(val)} req / 15m</button>`
        )
        .join("")}
        </div>
      </div>`;
  }

  if (rt === "api_4xx_15m_gt") {
    return `
      <div class="form-group" style="margin-top:14px;">
        <label>Máximo de erros HTTP 4xx/403 tolerados em 15 minutos</label>
        <input type="number" min="10" value="${Number(p.max_4xx_15m || 250)}"
          oninput="_WIZ.params.max_4xx_15m = Number(this.value) || 50;" />
        <div class="wiz-chip-row">
          ${[50, 150, 250, 500, 1000]
        .map(
          (val) =>
            `<button type="button" class="wiz-chip ${Number(p.max_4xx_15m) === val ? "is-selected" : ""}" onclick="_WIZ.params.max_4xx_15m=${val}; renderRuleWizard();">${fmtNum(val)} erros 4xx</button>`
        )
        .join("")}
        </div>
      </div>`;
  }

  if (rt === "iam_sudden_admin_role_escalation" || rt === "iam_sudden_critical_role_escalation") {
    return `
      <div class="prov-box" style="margin-top:14px;">
        <div class="prov-label">Como a Detecção Funciona</div>
        <div style="font-size:13px; color:var(--text-2); line-height:1.5;">
          Compara todas as Service Accounts/chaves do projeto contra a baseline aprovada. Qualquer role contendo as palavras-chave abaixo ou listada nas roles de tomada total é tratada como <strong>ADMIN</strong>; qualquer outra role nova fora da baseline é tratada como <strong>Role Sensível/Crítica</strong>.
        </div>
      </div>
      <div class="form-grid" style="margin-top:12px;">
        <div class="form-group">
          <label>Palavras-chave de Role ADMIN</label>
          <input type="text" value="${esc((p.admin_keywords || ["admin"]).join(", "))}"
            oninput="_WIZ.params.admin_keywords = this.value.split(',').map(s=>s.trim()).filter(Boolean);" />
        </div>
        <div class="form-group">
          <label>Roles Primitivas Equivalentes a ADMIN</label>
          <input type="text" value="${esc((p.admin_exact_roles || ["roles/owner", "roles/editor"]).join(", "))}"
            oninput="_WIZ.params.admin_exact_roles = this.value.split(',').map(s=>s.trim()).filter(Boolean);" />
        </div>
      </div>`;
  }

  if (rt === "sa_user_keys_gt") {
    return `
      <div class="form-group" style="margin-top:14px;">
        <label>Quantidade máxima permitida de chaves JSON USER_MANAGED por Service Account</label>
        <input type="number" min="0" max="10" value="${Number(p.max_keys ?? 0)}"
          oninput="_WIZ.params.max_keys = Math.max(0, Number(this.value) || 0);" />
      </div>`;
  }

  if (rt === "dangerous_firewall_rule") {
    const portLabels = [
      ["22", "22 (SSH)"],
      ["3389", "3389 (RDP)"],
      ["5432", "5432 (PostgreSQL)"],
      ["3306", "3306 (MySQL)"],
      ["6379", "6379 (Redis)"],
      ["27017", "27017 (MongoDB)"],
      ["9200", "9200 (Elasticsearch)"],
    ];
    const selPorts = new Set((p.blocked_public_ports || []).map(String));
    return `
      <div class="form-group" style="margin-top:14px;">
        <label>Portas proibidas para exposição pública (0.0.0.0/0) — além de IPProtocol=ALL</label>
        <input type="text" value="${esc((p.blocked_public_ports || []).join(", "))}"
          oninput="_WIZ.params.blocked_public_ports = this.value.split(',').map(s=>s.trim()).filter(Boolean);" />
        <div class="wiz-chip-row">
          ${portLabels
        .map(
          ([pnum, plbl]) =>
            `<button type="button" class="wiz-chip ${selPorts.has(pnum) ? "is-selected" : ""}" onclick="wizTogglePortChip('${pnum}')">${esc(plbl)}</button>`
        )
        .join("")}
        </div>
      </div>`;
  }

  if (rt === "unauthorized_snapshot_created") {
    const allowSched = p.allow_auto_scheduled !== false;
    return `
      <div class="form-group" style="margin-top:14px;">
        <label style="display:flex; align-items:center; gap:10px; cursor:pointer;">
          <input type="checkbox" ${allowSched ? "checked" : ""} style="width:18px; height:18px;"
            onchange="_WIZ.params.allow_auto_scheduled = this.checked;" />
          <span>Permitir automaticamente snapshots gerados por agendas oficiais (Snapshot Schedules)</span>
        </label>
      </div>`;
  }

  if (rt === "critical_quota_drift") {
    return `
      <div class="form-grid" style="margin-top:14px;">
        <div class="form-group">
          <label>Máx. vCPUs Compute Engine</label>
          <input type="number" min="0" value="${Number(p.max_gce_cpus ?? 64)}"
            oninput="_WIZ.params.max_gce_cpus = Number(this.value);" />
        </div>
        <div class="form-group">
          <label>Máx. GPUs Compute Engine</label>
          <input type="number" min="0" value="${Number(p.max_gce_gpus ?? 0)}"
            oninput="_WIZ.params.max_gce_gpus = Number(this.value);" />
        </div>
        <div class="form-group">
          <label>Máx. BigQuery Scan Diário (MiB)</label>
          <input type="number" min="0" value="${Number(p.max_bq_daily_mib ?? 10240)}"
            oninput="_WIZ.params.max_bq_daily_mib = Number(this.value);" />
        </div>
        <div class="form-group">
          <label>Máx. Vertex AI RPM (us-central1)</label>
          <input type="number" min="0" value="${Number(p.max_vertex_usc1_rpm ?? 6000)}"
            oninput="_WIZ.params.max_vertex_usc1_rpm = Number(this.value);" />
        </div>
        <div class="form-group">
          <label>Máx. Gemini API Req / Dia</label>
          <input type="number" min="0" value="${Number(p.max_gemini_daily_rpd ?? 5000)}"
            oninput="_WIZ.params.max_gemini_daily_rpd = Number(this.value);" />
        </div>
      </div>`;
  }

  const baseVmsCount = (STATE?.settings?.allowed_known_vms || []).length;
  return `
    <div class="prov-box" style="margin-top:14px;">
      <div class="prov-label">Parâmetros Automáticos</div>
      <div style="font-size:13px; color:var(--text-2); line-height:1.5;">
        Esta condição não exige parâmetros numéricos adicionais — ela utiliza automaticamente o estado em tempo real e a baseline do seu projeto${rt === "unknown_vm_running" ? ` (${baseVmsCount} VM(s) atualmente na baseline)` : ""}.
        ${rt === "unknown_vm_running" && baseVmsCount === 0
      ? `<div style="margin-top:10px;"><button type="button" class="btn btn-sm btn-white" onclick="adoptCurrentProjectBaseline()">Importar VMs Atuais para a Baseline Agora</button></div>`
      : ""
    }
      </div>
    </div>`;
}

function renderRuleWizard() {
  const stepTitles = [
    [1, "O que Proteger"],
    [2, "Condição & Gatilho"],
    [3, "Resposta do Disjuntor"],
    [4, "Revisão & Ativar"],
  ];
  document.getElementById("wizStepsBar").innerHTML = stepTitles
    .map(([num, lbl]) => {
      const cls = _WIZ.step === num ? "is-active" : _WIZ.step > num ? "is-done" : "";
      return `
        <button type="button" class="wiz-step-pill ${cls}" onclick="wizGoStep(${num})">
          <span class="wiz-num">${_WIZ.step > num ? "✓" : num}</span>
          <span>${esc(lbl)}</span>
        </button>`;
    })
    .join("");

  const bodyEl = document.getElementById("wizBody");
  const footEl = document.getElementById("wizFooter");

  if (_WIZ.step === 1) {
    bodyEl.innerHTML = `
      <div>
        <div style="font-size:14.5px; font-weight:700; margin-bottom:8px;">Comece por um Modelo Pronto (1 Clique)</div>
        <div class="wiz-cards-grid" style="margin-bottom:20px;">
          ${WIZ_PRESETS.map(
      (pr, i) => `
            <button type="button" class="wiz-choice-card" onclick="wizApplyPreset(${i})">
              <span class="badge badge-ok" style="align-self:flex-start;">${esc(pr.category)}</span>
              <div class="wiz-choice-title">${esc(pr.label)}</div>
              <div class="wiz-choice-desc">Ação padrão: <code>${esc(pr.action)}</code></div>
            </button>`
    ).join("")}
        </div>

        <div style="font-size:14.5px; font-weight:700; margin-bottom:8px;">Ou escolha o Domínio da Nuvem</div>
        <div class="wiz-cards-grid">
          ${WIZ_CATEGORIES.map(
      (c) => `
            <button type="button" class="wiz-choice-card ${_WIZ.category === c.id ? "is-selected" : ""}" onclick="wizSelectCategory('${c.id}')">
              <div class="wiz-choice-title">${esc(c.title)}</div>
              <div class="wiz-choice-desc">${esc(c.desc)}</div>
            </button>`
    ).join("")}
        </div>
      </div>`;
  } else if (_WIZ.step === 2) {
    const typesForCat = Object.entries(WIZ_RULE_TYPES).filter(([, m]) => m.category === _WIZ.category);
    bodyEl.innerHTML = `
      <div>
        <div style="font-size:14.5px; font-weight:700; margin-bottom:8px;">
          Escolha a condição monitorada em <span class="code-dim">${esc(_WIZ.category)}</span>
        </div>
        <div class="wiz-cards-grid">
          ${typesForCat
        .map(
          ([rtKey, m]) => `
            <button type="button" class="wiz-choice-card ${_WIZ.rule_type === rtKey ? "is-selected" : ""}" onclick="wizSelectRuleType('${rtKey}')">
              <div class="wiz-choice-title">${esc(m.title)}</div>
              <div class="wiz-choice-desc">${esc(m.desc)}</div>
            </button>`
        )
        .join("")}
        </div>
        ${_renderWizParamsForm()}
      </div>`;
  } else if (_WIZ.step === 3) {
    const actions = WIZ_ACTIONS_BY_CAT[_WIZ.category] || WIZ_ACTIONS_BY_CAT.APIS;
    if (!actions.some((a) => a.id === _WIZ.action)) {
      _WIZ.action = actions[0].id;
    }
    bodyEl.innerHTML = `
      <div>
        <div style="font-size:14.5px; font-weight:700; margin-bottom:8px;">
          1. O que o Disjuntor deve executar quando esta condição disparar?
        </div>
        <div class="wiz-cards-grid" style="margin-bottom:20px;">
          ${actions
        .map(
          (act) => `
            <button type="button" class="wiz-choice-card ${_WIZ.action === act.id ? "is-selected" : ""}"
              onclick="_WIZ.action='${act.id}'; renderRuleWizard();">
              <div class="wiz-choice-title">${esc(act.title)}</div>
              <div class="wiz-choice-desc">${esc(act.desc)}</div>
            </button>`
        )
        .join("")}
        </div>

        <div style="font-size:14.5px; font-weight:700; margin-bottom:8px;">
          2. Nível de Severidade Visual do Alerta
        </div>
        <div class="wiz-chip-row">
          ${[
        ["CRITICAL", "CRITICAL — Emergência Vermelha Pulsante"],
        ["HIGH", "HIGH — Alta Prioridade"],
        ["WARNING", "WARNING — Atenção Operacional (Âmbar)"],
        ["MEDIUM", "MEDIUM — Monitoramento"],
      ]
        .map(
          ([sev, lbl]) => `
            <button type="button" class="wiz-chip ${_WIZ.severity === sev ? "is-selected" : ""}"
              onclick="_WIZ.severity='${sev}'; renderRuleWizard();">${esc(lbl)}</button>`
        )
        .join("")}
        </div>
      </div>`;
  } else {
    _wizAutoDraftMeta();
    bodyEl.innerHTML = `
      <div style="display:flex; flex-direction:column; gap:14px;">
        <div class="wiz-summary-box">
          <div style="font-family:var(--font-mono); font-size:11.5px; color:var(--ok-led); font-weight:700;">
            RESUMO EM LINGUAGEM NATURAL
          </div>
          <div style="font-size:14px; color:var(--text-1);">
            <strong>Gatilho:</strong> ${esc(_wizHumanSummary())}
          </div>
          <div style="font-size:13.5px; color:var(--text-2);">
            <strong>Severidade:</strong> <span class="code-dim">${esc(_WIZ.severity)}</span> &bull;
            <strong>Resposta Automática:</strong> <span class="code-dim">${esc(_WIZ.action)}</span>
            ${_WIZ.action === "ALERT_ONLY"
        ? "(apenas alerta, sem desligar recursos)"
        : "(executa o bloqueio real quando a Chave Geral estiver em ARMADO, ou simula em SIMULAÇÃO)"
      }
          </div>
        </div>

        <div class="form-grid">
          <div class="form-group">
            <label>Nome Amigável do Relé</label>
            <input type="text" value="${esc(_WIZ.name)}"
              oninput="_WIZ.name = this.value; _WIZ.customTitleTouched = true;" />
          </div>
          <div class="form-group">
            <label>Identificador Único (ID)</label>
            <input type="text" value="${esc(_WIZ.id)}" ${_WIZ.isEdit ? "readonly" : ""}
              oninput="_WIZ.id = this.value.trim().replace(/[^a-zA-Z0-9_-]/g, '_'); _WIZ.customTitleTouched = true;" />
          </div>
        </div>

        <div class="form-group">
          <label>Descrição Explicativa (exibida no cartão do relé)</label>
          <input type="text" value="${esc(_WIZ.description)}"
            oninput="_WIZ.description = this.value; _WIZ.customTitleTouched = true;" />
        </div>

        <details>
          <summary style="cursor:pointer; font-family:var(--font-mono); font-size:12px; color:var(--text-3);">
            Ver JSON técnico gerado pelo assistente
          </summary>
          <pre style="margin-top:8px; padding:12px; background:var(--bg); border:1px solid var(--border); border-radius:8px; font-family:var(--font-mono); font-size:12px; overflow-x:auto;">${esc(
        JSON.stringify(
          {
            id: _WIZ.id,
            name: _WIZ.name,
            category: _WIZ.category,
            rule_type: _WIZ.rule_type,
            severity: _WIZ.severity,
            action: _WIZ.action,
            params: _WIZ.params,
            description: _WIZ.description,
            enabled: _WIZ.enabled,
          },
          null,
          2
        )
      )}</pre>
        </details>
      </div>`;
  }

  footEl.innerHTML = `
    <div>
      ${_WIZ.step > 1
      ? `<button type="button" class="btn" onclick="wizGoStep(${_WIZ.step - 1})">&larr; Voltar</button>`
      : `<span style="font-size:12.5px; color:var(--text-3);">Passo 1 de 4</span>`
    }
    </div>
    <div style="display:flex; gap:10px;">
      <button type="button" class="btn" onclick="closeRuleWizard()">Cancelar</button>
      ${_WIZ.step < 4
      ? `<button type="button" class="btn btn-white" onclick="wizGoStep(${_WIZ.step + 1})">Próximo Passo &rarr;</button>`
      : `<button type="button" class="btn btn-white" onclick="wizSaveRule()">${_WIZ.isEdit ? "Salvar Alterações no Relé" : "Criar e Ativar Relé"}</button>`
    }
    </div>`;
}

async function wizSaveRule() {
  if (!_WIZ.id || !_WIZ.name) {
    showToast("Informe um nome e um identificador válido para o relé.", true);
    return;
  }
  if (
    (_WIZ.rule_type === "api_requests_15m_gt" || _WIZ.rule_type === "forbidden_api_enabled") &&
    (!_WIZ.params.services || _WIZ.params.services.length === 0)
  ) {
    showToast("Selecione ou digite ao menos uma API no Passo 2.", true);
    wizGoStep(2);
    return;
  }
  try {
    const payload = {
      id: _WIZ.id.trim(),
      name: _WIZ.name.trim(),
      category: _WIZ.category,
      rule_type: _WIZ.rule_type,
      severity: _WIZ.severity,
      action: _WIZ.action,
      params: _WIZ.params || {},
      description: _WIZ.description.trim(),
      enabled: _WIZ.enabled,
    };
    await apiFetch("/api/rules", { method: "POST", body: JSON.stringify(payload) });
    closeRuleWizard();
    showToast(`Relé '${payload.name}' salvo e ativo!`);
    await loadDashboard();
  } catch (err) {
    showToast(`Erro ao salvar relé: ${err.message}`, true);
  }
}

loadDashboard();
setInterval(loadDashboard, 25000);
