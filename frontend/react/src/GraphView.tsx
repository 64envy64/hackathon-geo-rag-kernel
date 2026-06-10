// Граф знаний: при открытии сразу показывает обзор (сущности + сводки) — без «пустого» тупика.
// Клик по сущности → её окрестность (SVG с иконками типов). Поле вопроса прокладывает маршрут
// по графу к доказательствам. Каждое ребро обязано иметь источник.
import { useEffect, useMemo, useRef, useState } from "react";
import type {
  EvidenceTarget, GraphCommunityEvidence, GraphCommunitySummary, GraphEntity, GraphRelation, Neighborhood,
} from "./api";
import { findEntities, graphCommunities, graphNeighborhood, graphSearch, targetFromSourceRef } from "./api";
import { EntityIcon, IconArrowUp, IconInfo, IconRefresh, IconSearch } from "./icons";
import { entityColor, entityTypeRu, errMsg, predicateRu } from "./ui";
import type { ToastFn } from "./Toasts";

export function GraphView(props: { toast: ToastFn; openEvidence: (t: EvidenceTarget) => void }) {
  const { toast, openEvidence } = props;
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [entities, setEntities] = useState<GraphEntity[]>([]);
  const [relations, setRelations] = useState<GraphRelation[]>([]);
  const [communities, setCommunities] = useState<GraphCommunitySummary[]>([]);
  const [center, setCenter] = useState<GraphEntity | null>(null);
  const [hood, setHood] = useState<Neighborhood | null>(null);
  const loaded = useRef(false);

  const nameOf = useMemo(() => {
    const m = new Map<string, GraphEntity>();
    for (const e of entities) m.set(e.entity_id, e);
    for (const e of hood?.entities ?? []) m.set(e.entity_id, e);
    return (id: string) => m.get(id);
  }, [entities, hood]);

  // обзор при первом открытии — граф не должен быть пустым тупиком
  async function loadOverview(notify = false) {
    setLoading(true);
    try {
      const [ents, comm] = await Promise.all([
        findEntities(undefined, undefined),
        graphCommunities(12, 4).then((r) => r.communities).catch(() => [] as GraphCommunitySummary[]),
      ]);
      setEntities(ents);
      setCommunities(comm);
      setRelations([]);
      setCenter(null);
      setHood(null);
      if (ents.length) selectEntity(ents[0]);
      else if (notify) toast("Граф пока пуст — загрузите промысловый отчёт со скважинами/свитами", "info");
    } catch (e) {
      if (notify) toast(`Не удалось загрузить граф: ${errMsg(e)}`, "error");
    } finally { setLoading(false); }
  }
  useEffect(() => { if (!loaded.current) { loaded.current = true; loadOverview(); } }, []);

  async function search() {
    const question = q.trim();
    if (!question || busy) return;
    setBusy(true);
    try {
      const g = await graphSearch(question);
      setEntities(g.entities ?? []);
      setRelations(g.relations ?? []);
      setCommunities(g.community_summaries ?? []);
      setCenter(null);
      setHood(null);
      if ((g.entities ?? []).length) selectEntity((g.entities ?? [])[0]);
      else toast("По этому вопросу в графе не нашлось сущностей", "info");
    } catch (e) {
      toast(`Ошибка поиска по графу: ${errMsg(e)}`, "error");
    } finally { setBusy(false); }
  }

  async function selectEntity(e: GraphEntity) {
    setCenter(e);
    try { setHood(await graphNeighborhood(e.entity_id, 1)); }
    catch (err) { setHood(null); toast(`Не удалось загрузить окрестность «${e.canonical_name}»: ${errMsg(err)}`, "error"); }
  }

  const shownRelations = hood?.relations?.length ? hood.relations : relations;
  const empty = !loading && entities.length === 0;

  return (
    <div className="page">
      <div className="page-head">
        <div className="row">
          <div>
            <h1 className="page-title">Граф знаний</h1>
            <p className="page-sub">Сущности (месторождения, скважины, пласты, свиты) и связи между ними. Каждое ребро привязано к источнику — связь без цитаты не существует.</p>
          </div>
          <span className="spacer" />
          <button className="btn btn-ghost" onClick={() => loadOverview(true)} title="Перезагрузить граф"><IconRefresh size={15} /> Обновить</button>
        </div>
      </div>

      <div className="row" style={{ marginBottom: 20 }}>
        <div className="search-field">
          <IconSearch size={17} />
          <input
            value={q} onChange={(e) => setQ(e.target.value)}
            placeholder="Спросите о связях: какие скважины вскрывают баженовскую свиту?"
            onKeyDown={(e) => { if (e.key === "Enter") search(); }}
          />
          <button className="send-btn" style={{ width: 32, height: 32 }} disabled={busy || !q.trim()} onClick={search} title="Найти по графу">
            {busy ? <span className="spinner" style={{ borderTopColor: "#fff", borderColor: "rgba(255,255,255,.4)" }} /> : <IconArrowUp size={16} />}
          </button>
        </div>
      </div>

      {loading && (
        <div style={{ display: "flex", flexDirection: "column", gap: 9 }}>
          <div className="sk sk-line" style={{ width: "40%", height: 16 }} />
          <div className="sk" style={{ height: 300, borderRadius: 14, marginTop: 6 }} />
        </div>
      )}

      {empty && (
        <div className="empty-card">
          <span className="glyph" style={{ color: "var(--muted)" }}><IconInfo size={22} /></span>
          <div>
            <b>Граф пока пуст</b>
            <div className="muted small" style={{ marginTop: 5 }}>
              Связи извлекаются при загрузке документов с промысловыми данными (скважины, свиты, исследования керна).
              Загрузите отчёт на вкладке «Документы» или нажмите «Обновить», если идёт обработка.
            </div>
          </div>
        </div>
      )}

      {!loading && entities.length > 0 && (
        <>
          <div className="sources-title">Сущности · нажмите, чтобы раскрыть связи</div>
          <div style={{ display: "flex", gap: 9, flexWrap: "wrap", marginBottom: 4 }} className="fadeup">
            {entities.map((e) => (
              <button
                key={e.entity_id}
                className={`ent-chip ${center?.entity_id === e.entity_id ? "selected" : ""}`}
                onClick={() => selectEntity(e)}
                title={`${e.canonical_name} — показать окрестность`}
              >
                <span className="glyph" style={{ color: entityColor(e.entity_type) }}><EntityIcon type={e.entity_type} size={15} /></span>
                {e.canonical_name}
                <span className="e-type">{entityTypeRu(e.entity_type)}</span>
              </button>
            ))}
          </div>
        </>
      )}

      {center && hood && hood.entities.length > 0 && (
        <div className="card graph-canvas fadeup">
          <NeighborhoodSvg center={center} hood={hood} onSelect={selectEntity} />
        </div>
      )}

      {communities.length > 0 && (
        <div style={{ marginTop: 24 }}>
          <div className="sources-title">Тематические сообщества графа</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 9 }} className="fadeup">
            {communities.map((c) => <CommunityRow key={c.community_id} c={c} openEvidence={openEvidence} />)}
          </div>
        </div>
      )}

      {shownRelations.length > 0 && (
        <div style={{ marginTop: 24 }}>
          <div className="sources-title">
            Связи {hood?.relations?.length ? `вокруг «${center?.canonical_name}»` : ""} · нажмите страницу для источника
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 9 }}>
            {shownRelations.map((r, i) => <RelationRow key={r.relation_id || i} r={r} nameOf={nameOf} openEvidence={openEvidence} />)}
          </div>
        </div>
      )}
    </div>
  );
}

function CommunityRow({ c, openEvidence }: { c: GraphCommunitySummary; openEvidence: (t: EvidenceTarget) => void }) {
  const evidence = c.evidence ?? [];
  return (
    <div className="card community lift">
      <div className="community-head">
        <b>{c.label}</b>
        <span className="community-meta">{c.entity_count} сущн. · {c.relation_count} связей</span>
      </div>
      <div className="community-text">{c.summary}</div>
      {evidence.length > 0 && (
        <div className="community-evidence">
          {evidence.slice(0, 4).map((ev, i) => (
            <button key={`${ev.relation_id}-${i}`} className="page-link" onClick={() => openEvidence(evTarget(ev, c.label))}>
              стр. {ev.page_number}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function evTarget(ev: GraphCommunityEvidence, label: string): EvidenceTarget {
  return { docId: ev.doc_id, page: ev.page_number, bbox: ev.bbox ?? null, bboxes: ev.bbox ? [ev.bbox] : [], quote: ev.quote || "", title: `${label} · PDF стр. ${ev.page_number}` };
}

function RelationRow(props: { r: GraphRelation; nameOf: (id: string) => GraphEntity | undefined; openEvidence: (t: EvidenceTarget) => void }) {
  const { r, nameOf, openEvidence } = props;
  const subj = nameOf(r.subject_entity_id);
  const obj = nameOf(r.object_entity_id);
  const ref = (r.source_refs ?? [])[0];
  const value = r.qualifiers?.value ? ` = ${r.qualifiers.value}${r.qualifiers.unit ? ` ${r.qualifiers.unit}` : ""}` : "";
  return (
    <div className="card rel-card lift">
      <div className="rel-head">
        <EntName e={subj} fallback={r.subject_entity_id} />
        <span className="rel-pred" title={r.predicate}>{predicateRu(r.predicate)}</span>
        <EntName e={obj} fallback={r.object_entity_id} />
        {value && <span className="mono muted">{value}</span>}
      </div>
      {ref && (
        <div className="rel-quote">
          {ref.quote ? `«${ref.quote}»` : "Источник без цитаты"}
          <div style={{ marginTop: 8 }}>
            <button className="page-link" onClick={() => openEvidence(targetFromSourceRef(ref, `${subj?.canonical_name ?? ""} ${predicateRu(r.predicate)} ${obj?.canonical_name ?? ""}`.trim()))}>
              PDF стр. {ref.page_number}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function EntName({ e, fallback }: { e: GraphEntity | undefined; fallback: string }) {
  if (!e) return <span className="muted mono">{fallback.slice(0, 12)}</span>;
  return (
    <span className="ent-name">
      <span className="ent-glyph" style={{ color: entityColor(e.entity_type) }}><EntityIcon type={e.entity_type} size={15} /></span>
      {e.canonical_name}
    </span>
  );
}

/* ── radial SVG diagram with entity-type icons (no deps) ─ */

const W = 780;
const H = 470;

function NeighborhoodSvg({ center, hood, onSelect }: { center: GraphEntity; hood: Neighborhood; onSelect: (e: GraphEntity) => void }) {
  const [hover, setHover] = useState<string | null>(null);

  const positions = useMemo(() => {
    const pos = new Map<string, { x: number; y: number }>();
    const cx = W / 2, cy = H / 2;
    pos.set(center.entity_id, { x: cx, y: cy });
    const others = hood.entities.filter((e) => e.entity_id !== center.entity_id);
    const R = Math.min(W, H) / 2 - 86;
    others.forEach((e, i) => {
      const a = (2 * Math.PI * i) / Math.max(others.length, 1) - Math.PI / 2;
      pos.set(e.entity_id, { x: cx + R * Math.cos(a), y: cy + R * Math.sin(a) });
    });
    return pos;
  }, [center.entity_id, hood.entities]);

  const edges = hood.relations.filter((r) => positions.has(r.subject_entity_id) && positions.has(r.object_entity_id));

  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Окрестность ${center.canonical_name}`}>
      {edges.map((r, i) => {
        const a = positions.get(r.subject_entity_id)!;
        const b = positions.get(r.object_entity_id)!;
        const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
        const hot = hover != null && (r.subject_entity_id === hover || r.object_entity_id === hover);
        return (
          <g key={r.relation_id || i}>
            <line className={`gedge ${hot ? "hot" : ""}`} x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
            {hot && <text className="gedge-label" x={mx} y={my - 6} textAnchor="middle">{predicateRu(r.predicate)}</text>}
          </g>
        );
      })}
      {hood.entities.map((e) => {
        const p = positions.get(e.entity_id);
        if (!p) return null;
        const isCenter = e.entity_id === center.entity_id;
        const rr = isCenter ? 28 : 23;
        const color = entityColor(e.entity_type);
        return (
          <g
            key={e.entity_id}
            className={`gnode ${isCenter ? "center" : ""}`}
            transform={`translate(${p.x} ${p.y})`}
            onClick={() => { if (!isCenter) onSelect(e); }}
            onMouseEnter={() => setHover(e.entity_id)}
            onMouseLeave={() => setHover((h) => (h === e.entity_id ? null : h))}
          >
            <circle className="halo" r={rr} style={{ stroke: hover === e.entity_id || isCenter ? color : undefined }} />
            <g transform={`translate(${-(isCenter ? 11 : 9)} ${-(isCenter ? 11 : 9)})`} style={{ color }}>
              <EntityIcon type={e.entity_type} size={isCenter ? 22 : 18} />
            </g>
            <text className="gname" y={rr + 16} textAnchor="middle">{trim(e.canonical_name, 22)}</text>
            <text className="gtype" y={rr + 30} textAnchor="middle">{entityTypeRu(e.entity_type)}</text>
          </g>
        );
      })}
    </svg>
  );
}

const trim = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
