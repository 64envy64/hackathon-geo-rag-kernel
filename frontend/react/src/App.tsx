import { useEffect, useState } from "react";
import type { CSSProperties } from "react";
import type { Answer, Evidence, QueryMode } from "./api";
import { evidenceFromAnswer, inferenceMode, query } from "./api";
import { PageBboxViewer } from "./PageBboxViewer";

const GRADE: Record<string, { cls: string; label: string; color: string }> = {
  grounded: { cls: "grounded", label: "Grounded", color: "#2ecc71" },
  partially_grounded: { cls: "partial", label: "Partially grounded", color: "#f1c40f" },
  insufficient_evidence: { cls: "insufficient", label: "Недостаточно данных", color: "#e74c3c" },
};

export function App() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState<QueryMode>("auto");
  const [busy, setBusy] = useState(false);
  const [ans, setAns] = useState<Answer | null>(null);
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [active, setActive] = useState(-1);
  const [env, setEnv] = useState("");

  useEffect(() => { inferenceMode().then(setEnv); }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "TEXTAREA" || !evidence.length) return;
      if (e.key === "j") setActive((i) => (i + 1) % evidence.length);
      if (e.key === "k") setActive((i) => (i - 1 + evidence.length) % evidence.length);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [evidence.length]);

  async function ask() {
    if (!q.trim()) return;
    setBusy(true);
    try {
      const a = await query(q.trim(), mode);
      setAns(a);
      const ev = evidenceFromAnswer(a);
      setEvidence(ev);
      setActive(ev.length ? 0 : -1);
    } finally {
      setBusy(false);
    }
  }

  const grade = ans ? GRADE[ans.grounding_status] ?? GRADE.partially_grounded : null;
  const remote = env === "remote";
  const cur = active >= 0 ? evidence[active] : null;

  return (
    <div style={S.app}>
      <header style={S.header}>
        <b>Kernel</b>
        <span style={S.sub}>evidence viewer — answer → citation → exact page region</span>
        <span style={{ ...S.badge, marginLeft: "auto", color: remote ? "#e74c3c" : "#2ecc71" }}>
          {remote ? "🔴 REMOTE · данные покидают периметр" : "🟢 LOCAL · zero-egress"}
        </span>
      </header>
      <main style={S.main}>
        <section style={S.left}>
          <textarea style={S.textarea} value={q} onChange={(e) => setQ(e.target.value)}
            placeholder="Вопрос геолога, напр.: какая нефтенасыщенность пласта БС10 в скважине №247?"
            onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask(); }} />
          <div style={S.row}>
            <select value={mode} onChange={(e) => setMode(e.target.value as QueryMode)} style={S.input}>
              <option value="auto">auto</option><option value="accurate">accurate</option><option value="fast">fast</option>
            </select>
            <button onClick={ask} disabled={busy} style={S.primary}>{busy ? "…" : "Спросить"}</button>
          </div>

          {ans && (
            <div style={S.answer}>
              <div style={S.badges}>
                {grade && <span style={{ ...S.badge, color: grade.color, borderColor: grade.color }}>{grade.label}</span>}
                <span style={S.badge}>score {ans.grounding_score.toFixed(2)}</span>
                {ans.egress !== "none" && <span style={S.badge}>egress: {ans.egress}</span>}
              </div>
              <div>{ans.answer}</div>
              {evidence.length ? (
                <>
                  <div style={S.muted}>Доказательства (клик → подсветка области):</div>
                  <div style={S.chips}>
                    {evidence.map((c, i) => (
                      <div key={i} title={c.quote} onClick={() => setActive(i)}
                        style={{ ...S.chip, ...(i === active ? S.chipActive : {}), borderStyle: c.isFact ? "dashed" : "solid" }}>
                        {c.label}
                      </div>
                    ))}
                  </div>
                </>
              ) : (
                <div style={S.muted}>Локальных цитат нет (загрузите документ и переспросите).</div>
              )}
              <details style={{ marginTop: 10 }}>
                <summary style={S.muted}>Почему этот ответ? (retrieval trace)</summary>
                <pre style={S.pre}>{JSON.stringify({
                  route: ans.trace?.route, retrieved: ans.trace?.retrieved, reranked: ans.trace?.reranked,
                  reranker_model_id: ans.trace?.reranker_model_id || "(none)",
                  facts: ans.trace?.facts?.length ?? 0, inference_mode: ans.inference_mode,
                }, null, 2)}</pre>
              </details>
            </div>
          )}
        </section>
        <section style={S.right}>
          {cur ? (
            <PageBboxViewer docId={cur.docId} page={cur.page} bbox={cur.bbox} bboxes={cur.bboxes} />
          ) : (
            <div style={S.empty}>Кликните по цитате слева, чтобы открыть страницу с подсветкой области.</div>
          )}
        </section>
      </main>
    </div>
  );
}

const S: Record<string, CSSProperties> = {
  app: { background: "#0f1216", color: "#e7ecf2", font: "14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif", minHeight: "100vh" },
  header: { padding: "10px 16px", borderBottom: "1px solid #2a313c", display: "flex", gap: 12, alignItems: "center" },
  sub: { color: "#9aa6b2", fontSize: 12 },
  main: { display: "grid", gridTemplateColumns: "440px 1fr", height: "calc(100vh - 49px)" },
  left: { borderRight: "1px solid #2a313c", padding: 14, overflow: "auto" },
  right: { padding: 14, overflow: "auto", background: "#0b0e12" },
  textarea: { width: "100%", background: "#171c23", color: "#e7ecf2", border: "1px solid #2a313c", borderRadius: 8, padding: 10, minHeight: 54 },
  row: { display: "flex", gap: 8, alignItems: "center", marginTop: 8 },
  input: { background: "#171c23", color: "#e7ecf2", border: "1px solid #2a313c", borderRadius: 8, padding: "8px 12px" },
  primary: { background: "#4ea1ff", color: "#06121f", border: "1px solid #4ea1ff", borderRadius: 8, padding: "8px 12px", fontWeight: 600, cursor: "pointer" },
  answer: { marginTop: 14, background: "#171c23", border: "1px solid #2a313c", borderRadius: 10, padding: 12 },
  badges: { display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 8 },
  badge: { fontSize: 11, padding: "3px 8px", borderRadius: 999, border: "1px solid #2a313c" },
  chips: { display: "flex", gap: 6, flexWrap: "wrap", marginTop: 10 },
  chip: { fontSize: 12, padding: "4px 9px", borderRadius: 7, background: "#1d2530", border: "1px solid #2a313c", cursor: "pointer" },
  chipActive: { borderColor: "#4ea1ff", color: "#4ea1ff" },
  muted: { color: "#9aa6b2", marginTop: 10 },
  pre: { whiteSpace: "pre-wrap", background: "#0b0e12", border: "1px solid #2a313c", borderRadius: 8, padding: 8, fontSize: 12 },
  empty: { color: "#9aa6b2", padding: 24 },
};
