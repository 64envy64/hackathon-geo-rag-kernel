// Чат: вопрос → ответ с claims, цитатами [n] и трассировкой. История сессии — стопка карточек.
import { useEffect, useMemo, useRef, useState } from "react";
import type { Answer, Citation, DocumentInfo, EvidenceTarget, Fact, QueryMode } from "./api";
import { ABSTENTION_RU, listDocuments, query, shortDoc, targetFromCitation } from "./api";
import { GroundingBadge, errMsg } from "./ui";
import type { ToastFn } from "./Toasts";

interface ChatItem {
  id: number;
  question: string;
  mode: QueryMode;
  answer: Answer | null;
  error: string | null;
  pending: boolean;
}

const MODES: { value: QueryMode; label: string; hint: string }[] = [
  { value: "fast", label: "Быстро", hint: "RRF без реранкера" },
  { value: "auto", label: "Авто", hint: "режим выбирается автоматически" },
  { value: "accurate", label: "Точно", hint: "RRF + cross-encoder rerank" },
];

export function ChatView(props: { toast: ToastFn; openEvidence: (t: EvidenceTarget) => void }) {
  const { toast, openEvidence } = props;
  const [q, setQ] = useState("");
  const [mode, setMode] = useState<QueryMode>("fast");
  const [items, setItems] = useState<ChatItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [docsError, setDocsError] = useState(false);
  const seq = useRef(0);

  const indexedDocs = useMemo(() => docs.filter((d) => d.status === "indexed"), [docs]);
  const queryDocIds = selectedDocIds.length ? selectedDocIds : indexedDocs.map((d) => d.doc_id);

  async function refreshDocs() {
    try {
      const next = await listDocuments();
      setDocs(next);
      setDocsError(false);
      const live = new Set(next.filter((d) => d.status === "indexed").map((d) => d.doc_id));
      setSelectedDocIds((ids) => ids.filter((id) => live.has(id)));
    } catch {
      setDocsError(true);
    }
  }

  useEffect(() => { refreshDocs(); }, []);

  function toggleDoc(id: string) {
    setSelectedDocIds((ids) => (
      ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]
    ));
  }

  async function ask() {
    const question = q.trim();
    if (!question || busy) return;
    const id = ++seq.current;
    setItems((xs) => [{ id, question, mode, answer: null, error: null, pending: true }, ...xs]);
    setQ("");
    setBusy(true);
    try {
      const a = await query(question, mode, 8, queryDocIds);
      setItems((xs) => xs.map((x) => (x.id === id ? { ...x, answer: a, pending: false } : x)));
    } catch (e) {
      const m = errMsg(e);
      setItems((xs) => xs.map((x) => (x.id === id ? { ...x, error: m, pending: false } : x)));
      toast(`Ошибка запроса: ${m}`, "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h1 className="view-title">Чат</h1>
      <p className="view-sub">Ответы строятся только на загруженных документах — каждая претензия привязана к странице и области.</p>

      <div className="ask-bar">
        <div className="doc-scope">
          <div className="scope-head">
            <span>Документы</span>
            <button className="link-btn" onClick={refreshDocs}>Обновить</button>
          </div>
          {docsError && <span className="chip bad">список недоступен</span>}
          {!docsError && indexedDocs.length === 0 && <span className="chip warn">нет indexed документов</span>}
          {!docsError && indexedDocs.length > 0 && (
            <div className="scope-chips">
              <button
                className={`chip clickable ${selectedDocIds.length === 0 ? "accent" : ""}`}
                onClick={() => setSelectedDocIds([])}
                title="Использовать все indexed документы из списка, исключая orphan записи в store"
              >
                все indexed ({indexedDocs.length})
              </button>
              {indexedDocs.map((d) => (
                <button
                  key={d.doc_id}
                  className={`chip clickable ${selectedDocIds.includes(d.doc_id) ? "accent" : ""}`}
                  onClick={() => toggleDoc(d.doc_id)}
                  title={d.doc_id}
                >
                  {d.filename || shortDoc(d.doc_id)}
                </button>
              ))}
            </div>
          )}
        </div>
        <textarea
          className="input"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Вопрос геолога, напр.: какая нефтенасыщенность пласта БС10 в скважине №247?"
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); }
          }}
        />
        <div className="ask-row">
          <div className="seg" role="radiogroup" aria-label="Режим">
            {MODES.map((m) => (
              <button
                key={m.value}
                className={mode === m.value ? "on" : ""}
                title={m.hint}
                onClick={() => setMode(m.value)}
              >
                {m.label}
              </button>
            ))}
          </div>
          <button className="btn btn-primary" style={{ marginLeft: "auto" }} disabled={busy || !q.trim()} onClick={ask}>
            {busy ? "Думаю…" : "Задать вопрос"}
          </button>
        </div>
      </div>

      {items.length === 0 && (
        <div className="empty-state">
          Задайте вопрос — система найдёт ответ в документах и покажет точные источники.
        </div>
      )}
      {items.map((it) => (
        <QACard key={it.id} item={it} openEvidence={openEvidence} />
      ))}
    </>
  );
}

/* ── answer card ───────────────────────────────────────── */

function QACard({ item, openEvidence }: { item: ChatItem; openEvidence: (t: EvidenceTarget) => void }) {
  const a = item.answer;
  return (
    <div className="card qa-card fadeup">
      <div className="qa-q">
        <span className="q-mark">?</span>
        <span>{item.question}</span>
      </div>

      {item.pending && (
        <div className="muted working" style={{ display: "flex", gap: 10, alignItems: "center" }}>
          <span className="spinner" /> Ищу ответ в документах…
        </div>
      )}
      {item.error && <div className="abstain">Не удалось получить ответ: {item.error}</div>}

      {a && <AnswerBody a={a} openEvidence={openEvidence} />}
    </div>
  );
}

function AnswerBody({ a, openEvidence }: { a: Answer; openEvidence: (t: EvidenceTarget) => void }) {
  const abstained = a.grounding_status === "insufficient_evidence";
  const citations = a.citations ?? [];
  const citIndex = new Map<string, number>(citations.map((c, i) => [c.citation_id, i]));
  const openCitation = (c: Citation) => openEvidence(targetFromCitation(c));

  return (
    <>
      <div className="qa-meta">
        <GroundingBadge status={a.grounding_status} score={a.grounding_score} />
        <span className="chip neutral" title="Режим инференса">{a.inference_mode}</span>
        {a.egress && a.egress !== "none" && <span className="chip bad">egress: {a.egress}</span>}
      </div>

      {abstained ? (
        <div className="abstain">
          {a.answer || ABSTENTION_RU}
          <div className="abstain-note">
            Честный отказ: система не выдумывает ответ без подтверждающих фрагментов в загруженных документах.
          </div>
        </div>
      ) : (
        <div className="qa-answer">{a.answer}</div>
      )}

      {!abstained && (a.claims?.length ?? 0) > 0 && (
        <div className="claims">
          {a.claims!.map((cl, i) => (
            <div key={i} className={`claim ${cl.supported === false ? "unsupported" : ""}`}>
              <span className="claim-dot">—</span>
              <span>
                {cl.claim_text}
                <span className="claim-cites">
                  {cl.citation_ids.map((cid) => {
                    const idx = citIndex.get(cid);
                    if (idx == null) return null;
                    return (
                      <button key={cid} className="cite-chip" onClick={() => openCitation(citations[idx])}>
                        {idx + 1}
                      </button>
                    );
                  })}
                </span>
              </span>
            </div>
          ))}
        </div>
      )}

      {citations.length > 0 && (
        <div className="sources">
          <div className="sources-title">Источники</div>
          {citations.map((c, i) => (
            <div key={c.citation_id || i} className="source-row" onClick={() => openCitation(c)}>
              <span className="cite-chip" style={{ flex: "none" }}>{i + 1}</span>
              <span className="source-quote">
                <b style={{ color: "var(--text)", fontWeight: 540 }}>{c.filename || shortDoc(c.doc_id)}</b>
                {c.quote ? ` — «${c.quote}»` : ""}
              </span>
              <span className="source-loc">стр. {c.page_number}</span>
            </div>
          ))}
        </div>
      )}

      {a.trace && <TraceDetails a={a} openEvidence={openEvidence} />}
    </>
  );
}

/* ── collapsible trace ─────────────────────────────────── */

function TraceDetails({ a, openEvidence }: { a: Answer; openEvidence: (t: EvidenceTarget) => void }) {
  const t = a.trace!;
  const facts: Fact[] = t.facts ?? [];
  const sub = t.subgraph ?? {};
  const subEntities = Array.isArray(sub.entities) ? sub.entities.length : 0;
  const subRelations = Array.isArray(sub.relations) ? sub.relations.length : 0;
  const communities = Array.isArray(sub.community_summaries) ? sub.community_summaries.length : 0;

  return (
    <details className="trace">
      <summary>Трассировка — почему этот ответ</summary>
      <div className="trace-body">
        <div className="trace-grid">
          <KV k="Маршрут" v={t.route || "—"} />
          <KV k="Найдено / реранк" v={`${t.retrieved ?? 0} → ${t.reranked ?? 0}`} />
          <KV k="Реранкер" v={t.reranker_model_id || "(выключен)"} />
          <KV k="Инференс" v={a.inference_mode || "—"} />
          {subEntities + subRelations > 0 && (
            <KV k="Подграф" v={`${subEntities} сущн. · ${subRelations} связей`} />
          )}
          {communities > 0 && <KV k="Сводки" v={String(communities)} />}
          {(t.candidates?.length ?? 0) > 0 && <KV k="Кандидаты" v={String(t.candidates!.length)} />}
        </div>
        {facts.length > 0 && (
          <table className="facts-table">
            <thead>
              <tr><th>Параметр</th><th>Значение</th><th>Ед.</th><th>Стр.</th></tr>
            </thead>
            <tbody>
              {facts.map((f) => (
                <tr
                  key={f.fact_id}
                  className={f.bbox ? "clickable" : ""}
                  title={f.source_text || ""}
                  onClick={() => {
                    if (!f.bbox) return;
                    openEvidence({
                      docId: f.doc_id, page: f.page_number, bbox: f.bbox, bboxes: [f.bbox],
                      quote: f.source_text || `${f.parameter} = ${f.raw_value || f.value}${f.unit || ""}`,
                      title: `Факт: ${f.parameter} · PDF стр. ${f.page_number}`,
                    });
                  }}
                >
                  <td>{f.parameter}</td>
                  <td className="mono">{f.raw_value || f.value}</td>
                  <td className="muted">{f.unit || ""}</td>
                  <td className="mono">{f.page_number}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </details>
  );
}

function KV({ k, v }: { k: string; v: string }) {
  return (
    <div className="trace-kv">
      <div className="k">{k}</div>
      <div className="v">{v}</div>
    </div>
  );
}
