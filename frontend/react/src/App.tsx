// Kernel — оболочка приложения: сайдбар (Чат / Документы / Граф) + env-бейдж,
// общая панель доказательств (страница + bbox) и стек тостов.
// Все три вью остаются смонтированными (display:none) — история чата, прогресс загрузок
// и результаты по графу не теряются при переключении.
import { useEffect, useState } from "react";
import type { EvidenceTarget } from "./api";
import { healthDependencies, readinessModels } from "./api";
import { ChatView } from "./ChatView";
import { DocumentsView } from "./DocumentsView";
import { EvidencePanel } from "./EvidencePanel";
import { GraphView } from "./GraphView";
import { ToastStack, useToasts } from "./Toasts";

type View = "chat" | "docs" | "graph";

const NAV: { id: View; label: string; icon: string }[] = [
  { id: "chat", label: "Чат", icon: "◈" },
  { id: "docs", label: "Документы", icon: "▤" },
  { id: "graph", label: "Граф", icon: "◉" },
];

export function App() {
  const [view, setView] = useState<View>("chat");
  const [evidence, setEvidence] = useState<EvidenceTarget | null>(null);
  const { toasts, toast, dismiss } = useToasts();
  const env = useEnvBadge();

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="wordmark">
          Kernel<span className="dot">.</span>
          <span className="tag">GEO-RAG</span>
        </div>
        <nav className="nav">
          {NAV.map((n) => (
            <button
              key={n.id}
              className={`nav-item ${view === n.id ? "active" : ""}`}
              onClick={() => setView(n.id)}
            >
              <span className="nav-icon">{n.icon}</span>
              {n.label}
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <span className="env-badge" title={env.title}>
            <span className={`pulse ${env.cls}`} />
            <span className="model">{env.text}</span>
          </span>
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

/* ── env badge: 'local · qwen3:4b' ─────────────────────── */

interface EnvBadge { text: string; cls: string; title: string; }

function useEnvBadge(): EnvBadge {
  const [mode, setMode] = useState<string>("");
  const [model, setModel] = useState<string>("");
  const [stub, setStub] = useState(false);

  useEffect(() => {
    let alive = true;
    healthDependencies()
      .then((d) => { if (alive) setMode(String(d.inference_mode ?? "unknown")); })
      .catch(() => { if (alive) setMode("offline"); });
    // /readiness/models is heavier (resolves models, may lazy-load) — fire-and-forget,
    // shape is being extended in parallel: render whatever keys exist.
    readinessModels()
      .then((r) => {
        if (!alive) return;
        setModel(pickModelId(r));
        setStub(hasStubFlag(r));
      })
      .catch(() => { /* readiness недоступен — бейдж останется без модели */ });
    return () => { alive = false; };
  }, []);

  if (mode === "offline") {
    return { text: "бэкенд недоступен", cls: "unknown", title: "Не удалось связаться с /health/dependencies" };
  }
  const m = mode || "…";
  const text = model ? `${m} · ${model}` : m;
  const cls = mode === "local" ? "" : mode === "remote" ? "remote" : "unknown";
  const title = stub
    ? "Модели в режиме заглушки (stub) — детерминированный фолбэк, не реальный LLM"
    : `Инференс: ${m}${model ? `, модель: ${model}` : ""}`;
  return { text: stub ? `${text} · stub` : text, cls: stub ? "unknown" : cls, title };
}

// tolerant model-id pick: agent A extends /readiness/models in parallel
const MODEL_KEYS = [
  "llm_model_id", "generation_model_id", "gateway_model_id", "chat_model_id",
  "model_id", "embedding_model_id",
];

function pickModelId(r: Record<string, unknown>): string {
  for (const k of MODEL_KEYS) {
    const v = r[k];
    if (typeof v === "string" && v && v !== "unknown") return shortenModel(v);
  }
  // fall back: any *_model_id string key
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

// "BAAI/bge-m3" → "bge-m3"; long ids stay readable in a 224px sidebar
const shortenModel = (s: string) => {
  const last = s.split("/").pop() ?? s;
  return last.length > 24 ? `${last.slice(0, 23)}…` : last;
};
