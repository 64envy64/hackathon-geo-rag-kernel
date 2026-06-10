// Kernel — app shell: startup-style left sidebar (Чат / Документы / Граф) + live env badge,
// a shared evidence slide-over (page + bbox), and a toast stack. All three views stay mounted
// (display:none) so chat history, upload progress and graph results survive view switches —
// and the floating chat dock (position:fixed inside the chat view) is hidden by that display:none
// whenever another view is active.
import { useEffect, useState } from "react";
import type { EvidenceTarget } from "./api";
import { healthDependencies, readinessModels } from "./api";
import { ChatView } from "./ChatView";
import { DocumentsView } from "./DocumentsView";
import { EvidencePanel } from "./EvidencePanel";
import { GraphView } from "./GraphView";
import { IconChat, IconDocs, IconGraph } from "./icons";
import { ToastStack, useToasts } from "./Toasts";

// minimal flat wordmark glyph (mineral/core cross-section) — no gradient, no cliché
const LogoMark = () => (
  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 3 20 7.5v9L12 21 4 16.5v-9z" /><path d="M4 7.5l8 4 8-4M12 11.5V21" />
  </svg>
);

type View = "chat" | "docs" | "graph";

const NAV: { id: View; label: string; Icon: typeof IconChat }[] = [
  { id: "chat", label: "Чат", Icon: IconChat },
  { id: "docs", label: "Документы", Icon: IconDocs },
  { id: "graph", label: "Граф знаний", Icon: IconGraph },
];

export function App() {
  const [view, setView] = useState<View>("chat");
  const [evidence, setEvidence] = useState<EvidenceTarget | null>(null);
  const { toasts, toast, dismiss } = useToasts();
  const env = useEnvBadge();

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark"><LogoMark /></span>
          <div>
            <div className="brand-name">Kernel</div>
            <div className="brand-tag">GEO-RAG</div>
          </div>
        </div>

        <div className="side-label">Рабочая область</div>
        <nav className="nav">
          {NAV.map(({ id, label, Icon }) => (
            <button
              key={id}
              className={`nav-item ${view === id ? "active" : ""}`}
              onClick={() => setView(id)}
            >
              <span className="nav-ic"><Icon size={18} /></span>
              <span className="nav-label">{label}</span>
            </button>
          ))}
        </nav>

        <div className="side-foot">
          <div className="env" title={env.title}>
            <span className={`env-dot ${env.cls}`} />
            <div style={{ minWidth: 0 }}>
              <div className="env-mode">{env.mode}</div>
              {env.model && <div className="env-model">{env.model}</div>}
            </div>
          </div>
        </div>
      </aside>

      <main className="main">
        <div className={`view ${view === "chat" ? "" : "hidden"}`}>
          <ChatView toast={toast} openEvidence={setEvidence} />
        </div>
        <div className={`view ${view === "docs" ? "" : "hidden"}`}>
          <DocumentsView toast={toast} />
        </div>
        <div className={`view ${view === "graph" ? "" : "hidden"}`}>
          <GraphView toast={toast} openEvidence={setEvidence} />
        </div>
      </main>

      <EvidencePanel target={evidence} onClose={() => setEvidence(null)} />
      <ToastStack toasts={toasts} dismiss={dismiss} />
    </div>
  );
}

/* ── env badge: 'remote · deepseek-v4-flash' ───────────── */

interface EnvBadge { mode: string; model: string; cls: string; title: string; }

function useEnvBadge(): EnvBadge {
  const [mode, setMode] = useState<string>("");
  const [model, setModel] = useState<string>("");
  const [stub, setStub] = useState(false);

  useEffect(() => {
    let alive = true;
    healthDependencies()
      .then((d) => { if (alive) setMode(String(d.inference_mode ?? "unknown")); })
      .catch(() => { if (alive) setMode("offline"); });
    readinessModels()
      .then((r) => {
        if (!alive) return;
        setModel(pickModelId(r));
        setStub(hasStubFlag(r));
      })
      .catch(() => { /* readiness unavailable — badge keeps mode only */ });
    return () => { alive = false; };
  }, []);

  if (mode === "offline") {
    return { mode: "Нет связи", model: "бэкенд недоступен", cls: "unknown", title: "Нет связи с /health/dependencies" };
  }
  const human = mode === "remote" ? "Онлайн" : mode === "local" ? "Локально" : mode || "…";
  const cls = mode === "local" ? "" : mode === "remote" ? "remote" : "unknown";
  const title = stub
    ? "Модели в режиме заглушки (stub) — детерминированный фолбэк, не реальная модель"
    : mode === "remote"
      ? `Open-weight модель через OpenRouter${model ? ` · ${model}` : ""}. Данные обрабатываются онлайн.`
      : `Локальный инференс, без передачи данных${model ? ` · ${model}` : ""}.`;
  return { mode: human, model: stub ? `${model || "—"} · заглушка` : model, cls: stub ? "unknown" : cls, title };
}

const MODEL_KEYS = [
  "llm_model_id", "generation_model_id", "gateway_model_id", "chat_model_id",
  "model_id", "embedding_model_id",
];

function pickModelId(r: Record<string, unknown>): string {
  for (const k of MODEL_KEYS) {
    const v = r[k];
    if (typeof v === "string" && v && v !== "unknown") return shortenModel(v);
  }
  for (const [k, v] of Object.entries(r)) {
    if (k.endsWith("_model_id") && typeof v === "string" && v && v !== "unknown") return shortenModel(v);
  }
  return "";
}

function hasStubFlag(r: Record<string, unknown>): boolean {
  for (const [k, v] of Object.entries(r)) {
    if (k.includes("stub") && v === true) return true;
    if (typeof v === "string" && v.toLowerCase().includes("stub")) return true;
  }
  return false;
}

const shortenModel = (s: string) => {
  const last = s.split("/").pop() ?? s;
  return last.length > 26 ? `${last.slice(0, 25)}…` : last;
};
