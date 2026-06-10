// Чат: плавающий чат-док (Legora-стиль) снизу по центру. Вопрос → ответ с claims, цитатами [n]
// и понятной трассировкой. Источники (scope документов) и режим поиска — реальные рычаги.
import { useEffect, useMemo, useRef, useState } from "react";
import type { Dispatch, ReactNode, SetStateAction } from "react";
import type { Answer, Citation, DocumentInfo, EvidenceTarget, Fact, QueryMode } from "./api";
import { ABSTENTION_RU, listDocuments, query, shortDoc, targetFromCitation, uploadDocument } from "./api";
import {
  IconArrowUp, IconChevron, IconDocs, IconGraph, IconInfo, IconPaperclip, IconRefresh, IconSearch,
} from "./icons";
import { GroundingBadge, errMsg } from "./ui";
import type { ToastFn } from "./Toasts";

interface ChatItem {
  id: number; question: string; mode: QueryMode;
  answer: Answer | null; error: string | null; pending: boolean;
}

const MODES: { value: QueryMode; label: string; hint: string }[] = [
  { value: "fast", label: "Быстрый", hint: "Поиск без точной доводки — самый быстрый ответ" },
  { value: "auto", label: "Авто", hint: "Система сама выбирает глубину поиска" },
  { value: "accurate", label: "Точный", hint: "С точным ранжированием, фактами и графом связей" },
];

const STARTERS: { q: string; hint: string; Icon: typeof IconSearch }[] = [
  { q: "Какая эффективная пористость определена в скважине 601?", hint: "Точный факт со ссылкой на страницу", Icon: IconSearch },
  { q: "В каких скважинах, вскрывших баженовскую свиту, проводились исследования керна?", hint: "Ответ через граф связей", Icon: IconGraph },
  { q: "Какое содержание метана (CH₄) в газе Уренгойского месторождения?", hint: "Данные из таблицы на скане", Icon: IconDocs },
  { q: "Какая нефтенасыщенность пласта БС10 в скважине №247?", hint: "Проверка честности: данных нет → отказ", Icon: IconInfo },
];

export function ChatView(props: { toast: ToastFn; openEvidence: (t: EvidenceTarget) => void }) {
  const { toast, openEvidence } = props;
  const [mode, setMode] = useState<QueryMode>("accurate");
  const [items, setItems] = useState<ChatItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const seq = useRef(0);
  const bottom = useRef<HTMLDivElement>(null);

  const indexedDocs = useMemo(() => docs.filter((d) => d.status === "indexed"), [docs]);
  const queryDocIds = selectedDocIds.length ? selectedDocIds : indexedDocs.map((d) => d.doc_id);

  async function refreshDocs() {
    try {
      const next = await listDocuments();
      setDocs(next);
      const live = new Set(next.filter((d) => d.status === "indexed").map((d) => d.doc_id));
      setSelectedDocIds((ids) => ids.filter((id) => live.has(id)));
    } catch { /* список недоступен — скоуп = все indexed */ }
  }
  useEffect(() => { refreshDocs(); }, []);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [items]);

  async function ask(question: string) {
    const text = question.trim();
    if (!text || busy) return;
    const id = ++seq.current;
    setItems((xs) => [...xs, { id, question: text, mode, answer: null, error: null, pending: true }]);
    setBusy(true);
    try {
      const a = await query(text, mode, 8, queryDocIds);
      setItems((xs) => xs.map((x) => (x.id === id ? { ...x, answer: a, pending: false } : x)));
    } catch (e) {
      const m = errMsg(e);
      setItems((xs) => xs.map((x) => (x.id === id ? { ...x, error: m, pending: false } : x)));
      toast(`Ошибка запроса: ${m}`, "error");
    } finally { setBusy(false); }
  }

  return (
    <div className="chat-wrap">
      <div className="chat-scroll">
        {items.length === 0 ? (
          <div className="chat-hero fadeup">
            <h1>Анализ геологической документации</h1>
            <p>Спросите о месторождении — ответ строится только на загруженных документах, каждое утверждение привязано к странице и области источника.</p>
            {docs.length > 0 && indexedDocs.length === 0 ? (
              <div className="hero-note"><span className="spinner" /> Документы ещё обрабатываются — задать вопрос можно будет, как только появится статус «Готов к поиску».</div>
            ) : indexedDocs.length === 0 ? (
              <div className="hero-note"><IconInfo size={15} /> Пока нет готовых документов. Нажмите <b>скрепку</b> в строке ниже или вкладку «Документы», чтобы загрузить файл.</div>
            ) : null}
            <div className="starter-grid">
              {STARTERS.map((s, i) => (
                <button key={i} className="starter" onClick={() => ask(s.q)} disabled={indexedDocs.length === 0}>
                  <span className="glyph"><s.Icon size={17} /></span>
                  <span>
                    {s.q}
                    <span style={{ display: "block", color: "var(--faint)", fontSize: 11.5, marginTop: 3 }}>{s.hint}</span>
                  </span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="chat-thread">
            {items.map((it) => <Turn key={it.id} item={it} openEvidence={openEvidence} />)}
            <div ref={bottom} />
          </div>
        )}
      </div>

      <ChatDock
        mode={mode} setMode={setMode} busy={busy} onAsk={ask}
        indexedDocs={indexedDocs} selectedDocIds={selectedDocIds} setSelectedDocIds={setSelectedDocIds}
        refreshDocs={refreshDocs} toast={toast}
      />
    </div>
  );
}

/* ── floating dock ─────────────────────────────────────── */

function ChatDock(props: {
  mode: QueryMode; setMode: Dispatch<SetStateAction<QueryMode>>;
  busy: boolean; onAsk: (q: string) => void;
  indexedDocs: DocumentInfo[]; selectedDocIds: string[];
  setSelectedDocIds: Dispatch<SetStateAction<string[]>>;
  refreshDocs: () => void; toast: ToastFn;
}) {
  const { mode, setMode, busy, onAsk, indexedDocs, selectedDocIds, setSelectedDocIds, refreshDocs, toast } = props;
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<null | "sources" | "mode">(null);
  const ta = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const scopeLabel = selectedDocIds.length
    ? `Выбрано · ${selectedDocIds.length}`
    : indexedDocs.length ? `Все документы · ${indexedDocs.length}` : "Источники";

  function grow() {
    const el = ta.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }
  function submit() {
    if (!q.trim() || busy) return;
    onAsk(q);
    setQ("");
    requestAnimationFrame(() => { if (ta.current) ta.current.style.height = "auto"; });
  }
  function toggleDoc(id: string) {
    setSelectedDocIds((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
  }
  async function onFiles(files: FileList | null) {
    if (!files || !files.length) return;
    for (const f of Array.from(files)) {
      try {
        const r = await uploadDocument(f);
        toast(r.deduplicated ? `«${f.name}» уже загружен` : `«${f.name}» загружается — следите на вкладке «Документы»`, r.deduplicated ? "info" : "ok");
      } catch (e) { toast(`Не удалось загрузить «${f.name}»: ${errMsg(e)}`, "error"); }
    }
    refreshDocs();
  }

  const modeLabel = MODES.find((m) => m.value === mode)?.label ?? mode;

  return (
    <div className="chatdock">
      <div className="chatbar">
        <textarea
          ref={ta} className="chatbar-input" rows={1} value={q}
          placeholder="Спросите о месторождении, пласте или скважине…"
          onChange={(e) => { setQ(e.target.value); grow(); }}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }}
        />

        <div className="chatbar-row">
          <div className="chatbar-tools">
            <div style={{ position: "relative" }}>
              <button className={`tool-pill ${selectedDocIds.length ? "on" : ""}`} onClick={() => setOpen(open === "sources" ? null : "sources")}>
                <span className="tp-ic"><IconDocs size={15} /></span>
                {scopeLabel}
                <span className="tp-chev"><IconChevron size={13} /></span>
              </button>
              {open === "sources" && (
                <Popover onClose={() => setOpen(null)}>
                  <div className="popover-label">Где искать ответ</div>
                  <button className="popover-item" onClick={() => setSelectedDocIds(() => [])}>
                    <span className="glyph"><IconDocs size={16} /></span>
                    <span className="pi-main"><div className="pi-name">Все документы</div><div className="pi-sub">{indexedDocs.length} готово к поиску</div></span>
                    {selectedDocIds.length === 0 && <span className="pi-check"><IconCheckMini /></span>}
                  </button>
                  {indexedDocs.map((d) => (
                    <button key={d.doc_id} className="popover-item" onClick={() => toggleDoc(d.doc_id)} title={d.doc_id}>
                      <span className="glyph"><IconDocs size={16} /></span>
                      <span className="pi-main"><div className="pi-name">{d.filename || shortDoc(d.doc_id)}</div><div className="pi-sub">{d.page_count || "—"} стр.</div></span>
                      {selectedDocIds.includes(d.doc_id) && <span className="pi-check"><IconCheckMini /></span>}
                    </button>
                  ))}
                  {indexedDocs.length === 0 && <div className="popover-empty">Нет готовых документов — загрузите файл ниже.</div>}
                  <div className="popover-sep" />
                  <button className="popover-item" onClick={() => fileInput.current?.click()}>
                    <span className="glyph"><IconPaperclip size={16} /></span>
                    <span className="pi-main"><div className="pi-name">Загрузить документ</div><div className="pi-sub">PDF · DOCX · скан · DjVu</div></span>
                  </button>
                  <button className="popover-item" onClick={() => { refreshDocs(); setOpen(null); }}>
                    <span className="glyph"><IconRefresh size={16} /></span>
                    <span className="pi-main"><div className="pi-name">Обновить список</div></span>
                  </button>
                </Popover>
              )}
            </div>

            <div style={{ position: "relative" }}>
              <button className="tool-pill" onClick={() => setOpen(open === "mode" ? null : "mode")}>
                <span className="tp-ic"><IconSearch size={15} /></span>
                {modeLabel}
                <span className="tp-chev"><IconChevron size={13} /></span>
              </button>
              {open === "mode" && (
                <Popover onClose={() => setOpen(null)}>
                  <div className="popover-label">Насколько тщательно искать</div>
                  {MODES.map((m) => (
                    <button key={m.value} className="popover-item" onClick={() => { setMode(m.value); setOpen(null); }}>
                      <span className="glyph"><IconSearch size={16} /></span>
                      <span className="pi-main"><div className="pi-name">{m.label}</div><div className="pi-sub">{m.hint}</div></span>
                      {mode === m.value && <span className="pi-check"><IconCheckMini /></span>}
                    </button>
                  ))}
                </Popover>
              )}
            </div>
          </div>

          <div className="chatbar-actions">
            <button className="icon-btn" title="Прикрепить документ" onClick={() => fileInput.current?.click()}>
              <IconPaperclip size={18} />
            </button>
            <button className="send-btn" title="Отправить (Enter)" disabled={busy || !q.trim()} onClick={submit}>
              {busy ? <span className="spinner" style={{ borderTopColor: "#fff", borderColor: "rgba(255,255,255,.4)", borderTopWidth: 2 }} /> : <IconArrowUp size={18} />}
            </button>
          </div>
        </div>

        <input
          ref={fileInput} type="file" multiple
          accept=".pdf,.docx,.doc,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.djvu,.djv"
          style={{ display: "none" }}
          onChange={(e) => { onFiles(e.target.files); e.target.value = ""; }}
        />
      </div>
    </div>
  );
}

function Popover({ children, onClose }: { children: ReactNode; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onDown = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) onClose(); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    const t = window.setTimeout(() => document.addEventListener("mousedown", onDown), 0);
    document.addEventListener("keydown", onKey);
    return () => { window.clearTimeout(t); document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [onClose]);
  return <div ref={ref} className="popover">{children}</div>;
}

const IconCheckMini = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5" /></svg>
);

/* ── turn (user + assistant) ───────────────────────────── */

function Turn({ item, openEvidence }: { item: ChatItem; openEvidence: (t: EvidenceTarget) => void }) {
  return (
    <div className="turn fadeup">
      <div className="turn-user"><div className="bubble-user">{item.question}</div></div>
      {item.pending ? (
        <div className="skeleton-answer">
          <div className="sk-hint"><span className="spinner" /> Ищу ответ в документах…</div>
          <div className="sk sk-line" style={{ width: "93%" }} />
          <div className="sk sk-line" style={{ width: "100%" }} />
          <div className="sk sk-line" style={{ width: "76%" }} />
        </div>
      ) : item.error ? (
        <div className="answer-card"><div className="abstain">Не удалось получить ответ: {item.error}</div></div>
      ) : item.answer ? (
        <div className="answer-card"><AnswerBody a={item.answer} openEvidence={openEvidence} /></div>
      ) : null}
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
      <div className="meta-row">
        <GroundingBadge status={a.grounding_status} score={a.grounding_score} />
        <ModelChip inferenceMode={a.inference_mode} egress={a.egress} />
      </div>

      {abstained ? (
        <div className="abstain">
          {a.answer || ABSTENTION_RU}
          <div className="note">Честный отказ: система не выдумывает ответ без подтверждающих фрагментов в документах. Попробуйте переформулировать вопрос или загрузить нужный отчёт.</div>
        </div>
      ) : (
        <div className="answer-text">{a.answer}</div>
      )}

      {!abstained && (a.claims?.length ?? 0) > 0 && (
        <div className="claims">
          {a.claims!.map((cl, i) => (
            <div key={i} className={`claim ${cl.supported === false ? "unsupported" : ""}`}>
              <span className="dot">●</span>
              <span>
                {cl.claim_text}
                <span className="cites">
                  {cl.citation_ids.map((cid) => {
                    const idx = citIndex.get(cid);
                    if (idx == null) return null;
                    return <button key={cid} className="cite-chip" onClick={() => openCitation(citations[idx])}>{idx + 1}</button>;
                  })}
                </span>
              </span>
            </div>
          ))}
        </div>
      )}

      {citations.length > 0 && (
        <div className="sources">
          <div className="sources-title">Источники · нажмите, чтобы открыть страницу</div>
          {citations.map((c, i) => (
            <div key={c.citation_id || i} className="source-row" onClick={() => openCitation(c)}>
              <span className="cite-chip">{i + 1}</span>
              <span className="source-main">
                <span className="source-name">
                  {c.filename || shortDoc(c.doc_id)}
                  {c.chunk_type === "figure_caption" && <span className="badge-fig">рисунок</span>}
                </span>
                {c.quote && <span className="source-quote">«{c.quote}»</span>}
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

function ModelChip({ inferenceMode, egress }: { inferenceMode: string; egress: string }) {
  if (inferenceMode === "local") {
    return <span className="chip" title="Инференс локально, данные не покидают периметр">локально · без передачи данных</span>;
  }
  if (egress === "remote-simulated") {
    return <span className="chip" title="Сетевой вызов не выполнялся (нет ключа/сети) — детерминированная заглушка">офлайн-заглушка</span>;
  }
  return <span className="chip" title="Ответ сгенерирован open-weight моделью через OpenRouter (проприетарные API не используются)">open-weight · онлайн</span>;
}

/* ── «как найден ответ» — человеко-понятная трассировка ── */

const ROUTE_RU = (r: string): string => {
  const s = (r || "").toLowerCase();
  if (s.includes("graph")) return "Граф связей";
  if (s.includes("fact")) return "Точные факты";
  if (s.includes("hybrid")) return "Гибридный (смысл + ключевые слова)";
  if (s.includes("dense") || s.includes("vector")) return "Семантический (по смыслу)";
  if (s.includes("sparse") || s.includes("bm25")) return "По ключевым словам";
  return r || "—";
};

function TraceDetails({ a, openEvidence }: { a: Answer; openEvidence: (t: EvidenceTarget) => void }) {
  const t = a.trace!;
  const facts: Fact[] = t.facts ?? [];
  const sub = t.subgraph ?? {};
  const subEntities = Array.isArray(sub.entities) ? sub.entities.length : 0;
  const subRelations = Array.isArray(sub.relations) ? sub.relations.length : 0;
  const communities = Array.isArray(sub.community_summaries) ? sub.community_summaries.length : 0;

  return (
    <details className="trace">
      <summary><span className="chev"><IconChevron size={13} /></span> Как найден этот ответ</summary>
      <div className="trace-body">
        <div className="trace-grid">
          <KV k="Способ поиска" v={ROUTE_RU(t.route)} />
          <KV k="Фрагменты (найдено → отобрано)" v={`${t.retrieved ?? 0} → ${t.reranked ?? 0}`} />
          <KV k="Точное ранжирование" v={t.reranker_model_id ? "включено" : "выключено"} title={t.reranker_model_id || undefined} />
          {subEntities + subRelations > 0 && <KV k="Связи в графе" v={`${subEntities} сущн. · ${subRelations} связей`} />}
          {communities > 0 && <KV k="Сводки по графу" v={String(communities)} />}
          {facts.length > 0 && <KV k="Точных фактов" v={String(facts.length)} />}
        </div>
        {facts.length > 0 && (
          <div>
            <div className="sources-title" style={{ marginTop: 2 }}>Точные числовые факты · нажмите для источника</div>
            <table className="facts-table">
              <thead><tr><th>Параметр</th><th>Значение</th><th>Ед.</th><th>Стр.</th></tr></thead>
              <tbody>
                {facts.map((f) => (
                  <tr
                    key={f.fact_id} className={f.bbox ? "clickable" : ""} title={f.source_text || ""}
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
          </div>
        )}
      </div>
    </details>
  );
}

function KV({ k, v, title }: { k: string; v: string; title?: string }) {
  return <div className="kv" title={title}><div className="k">{k}</div><div className="v">{v}</div></div>;
}
