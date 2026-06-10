// Граф: вопрос → подграф (сущности + связи с доказательствами), клик по сущности →
// окрестность (SVG-диаграмма, ручная радиальная раскладка — без тяжёлых зависимостей).
import { useMemo, useState } from "react";
import type {
  EvidenceTarget,
  GraphCommunityEvidence,
  GraphCommunitySummary,
  GraphEntity,
  GraphRelation,
  Neighborhood,
} from "./api";
import { graphNeighborhood, graphSearch, targetFromSourceRef } from "./api";
import { entityColor, entityTypeRu, errMsg, predicateRu } from "./ui";
import type { ToastFn } from "./Toasts";

export function GraphView(props: { toast: ToastFn; openEvidence: (t: EvidenceTarget) => void }) {
  const { toast, openEvidence } = props;
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [entities, setEntities] = useState<GraphEntity[]>([]);
  const [relations, setRelations] = useState<GraphRelation[]>([]);
  const [communities, setCommunities] = useState<GraphCommunitySummary[]>([]);
  const [searched, setSearched] = useState(false);
  const [center, setCenter] = useState<GraphEntity | null>(null);
  const [hood, setHood] = useState<Neighborhood | null>(null);

  // name resolution across search result + loaded neighborhood
  const nameOf = useMemo(() => {
    const m = new Map<string, GraphEntity>();
    for (const e of entities) m.set(e.entity_id, e);
    for (const e of hood?.entities ?? []) m.set(e.entity_id, e);
    return (id: string) => m.get(id);
  }, [entities, hood]);

  async function search() {
    const question = q.trim();
    if (!question || busy) return;
    setBusy(true);
    try {
      const g = await graphSearch(question);
      setEntities(g.entities ?? []);
      setRelations(g.relations ?? []);
      setCommunities(g.community_summaries ?? []);
      setSearched(true);
      setCenter(null);
      setHood(null);
      if (!(g.entities ?? []).length) toast("В графе не нашлось сущностей по этому вопросу", "info");
    } catch (e) {
      setCommunities([]);
      toast(`Ошибка поиска по графу: ${errMsg(e)}`, "error");
    } finally {
      setBusy(false);
    }
  }

  async function selectEntity(e: GraphEntity) {
    setCenter(e);
    try {
      setHood(await graphNeighborhood(e.entity_id, 1));
    } catch (err) {
      setHood(null);
      toast(`Не удалось загрузить окрестность «${e.canonical_name}»: ${errMsg(err)}`, "error");
    }
  }

  const shownRelations = hood?.relations?.length ? hood.relations : relations;

  return (
    <>
      <h1 className="view-title">Граф знаний</h1>
      <p className="view-sub">Сущности и связи, извлечённые из документов. Каждое ребро обязано иметь источник — связь без цитаты не существует.</p>

      <div className="ask-row" style={{ marginBottom: 24 }}>
        <input
          className="input"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Напр.: какие пласты вскрывает скважина 247?"
          onKeyDown={(e) => { if (e.key === "Enter") search(); }}
        />
        <button className="btn btn-primary" style={{ flex: "none" }} disabled={busy || !q.trim()} onClick={search}>
          {busy ? "Ищу…" : "Найти"}
        </button>
      </div>

      {!searched && (
        <div className="empty-state">Задайте вопрос — система выделит сущности и проложит маршрут по графу.</div>
      )}

      {searched && entities.length > 0 && (
        <>
          <div className="sources-title">Сущности</div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 8 }} className="fadeup">
            {entities.map((e) => (
              <button
                key={e.entity_id}
                className={`entity-chip ${center?.entity_id === e.entity_id ? "selected" : ""}`}
                onClick={() => selectEntity(e)}
                title={`${e.canonical_name} (${entityTypeRu(e.entity_type)}) — показать окрестность`}
              >
                <span className="e-dot" style={{ background: entityColor(e.entity_type) }} />
                {e.canonical_name}
                <span className="e-type">{entityTypeRu(e.entity_type)}</span>
              </button>
            ))}
          </div>
        </>
      )}

      {center && hood && hood.entities.length > 0 && (
        <div className="card graph-svg-wrap fadeup">
          <NeighborhoodSvg center={center} hood={hood} onSelect={selectEntity} />
        </div>
      )}

      {communities.length > 0 && (
        <div style={{ marginTop: 22 }}>
          <div className="sources-title">Сводки сообществ</div>
          <div className="community-list fadeup">
            {communities.map((c) => (
              <CommunitySummaryRow key={c.community_id} c={c} openEvidence={openEvidence} />
            ))}
          </div>
        </div>
      )}

      {shownRelations.length > 0 && (
        <div style={{ marginTop: 22 }}>
          <div className="sources-title">
            Связи {hood?.relations?.length ? `— окрестность «${center?.canonical_name}»` : ""}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {shownRelations.map((r, i) => (
              <RelationRow key={r.relation_id || i} r={r} nameOf={nameOf} openEvidence={openEvidence} />
            ))}
          </div>
        </div>
      )}

      {searched && entities.length === 0 && (
        <div className="empty-state">Пока пусто — загрузите документы, дождитесь стадии «Построение графа» и попробуйте снова.</div>
      )}
    </>
  );
}

function CommunitySummaryRow(props: {
  c: GraphCommunitySummary;
  openEvidence: (t: EvidenceTarget) => void;
}) {
  const { c, openEvidence } = props;
  const evidence = c.evidence ?? [];
  return (
    <div className="card community-row lift">
      <div className="community-head">
        <b>{c.label}</b>
        <span className="community-meta">
          {c.entity_count} сущн. · {c.relation_count} связей
        </span>
      </div>
      <div className="community-text">{c.summary}</div>
      {evidence.length > 0 && (
        <div className="community-evidence">
          {evidence.slice(0, 3).map((ev, i) => (
            <button
              key={`${ev.relation_id}-${i}`}
              className="page-link"
              onClick={() => openEvidence(targetFromCommunityEvidence(ev, c.label))}
            >
              PDF стр. {ev.page_number}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function targetFromCommunityEvidence(ev: GraphCommunityEvidence, label: string): EvidenceTarget {
  return {
    docId: ev.doc_id,
    page: ev.page_number,
    bbox: ev.bbox ?? null,
    bboxes: ev.bbox ? [ev.bbox] : [],
    quote: ev.quote || "",
    title: `${label} · PDF стр. ${ev.page_number}`,
  };
}

/* ── relation row with evidence ────────────────────────── */

function RelationRow(props: {
  r: GraphRelation;
  nameOf: (id: string) => GraphEntity | undefined;
  openEvidence: (t: EvidenceTarget) => void;
}) {
  const { r, nameOf, openEvidence } = props;
  const subj = nameOf(r.subject_entity_id);
  const obj = nameOf(r.object_entity_id);
  const ref = (r.source_refs ?? [])[0];
  const value = r.qualifiers?.value
    ? ` = ${r.qualifiers.value}${r.qualifiers.unit ? ` ${r.qualifiers.unit}` : ""}`
    : "";

  return (
    <div className="card relation-row lift">
      <div className="relation-head">
        <EntName e={subj} fallback={r.subject_entity_id} />
        <span className="relation-pred" title={r.predicate}>—{predicateRu(r.predicate)}→</span>
        <EntName e={obj} fallback={r.object_entity_id} />
        {value && <span className="mono muted">{value}</span>}
      </div>
      {ref && (
        <div className="relation-quote">
          {ref.quote ? `«${ref.quote}»` : "Источник без цитаты"}
          <button
            className="page-link"
            onClick={() => openEvidence(targetFromSourceRef(ref, `${subj?.canonical_name ?? ""} ${predicateRu(r.predicate)} ${obj?.canonical_name ?? ""}`.trim()))}
          >
            PDF стр. {ref.page_number}
          </button>
        </div>
      )}
    </div>
  );
}

function EntName({ e, fallback }: { e: GraphEntity | undefined; fallback: string }) {
  if (!e) return <span className="muted mono">{fallback.slice(0, 12)}</span>;
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
      <span className="e-dot" style={{ width: 7, height: 7, borderRadius: "50%", background: entityColor(e.entity_type), display: "inline-block" }} />
      <b style={{ fontWeight: 560 }}>{e.canonical_name}</b>
    </span>
  );
}

/* ── hand-rolled radial SVG diagram (no deps) ──────────── */

const W = 760;
const H = 460;

function NeighborhoodSvg(props: {
  center: GraphEntity;
  hood: Neighborhood;
  onSelect: (e: GraphEntity) => void;
}) {
  const { center, hood, onSelect } = props;

  const positions = useMemo(() => {
    const pos = new Map<string, { x: number; y: number }>();
    const cx = W / 2, cy = H / 2;
    pos.set(center.entity_id, { x: cx, y: cy });
    const others = hood.entities.filter((e) => e.entity_id !== center.entity_id);
    const R = Math.min(W, H) / 2 - 78;
    others.forEach((e, i) => {
      const a = (2 * Math.PI * i) / Math.max(others.length, 1) - Math.PI / 2;
      pos.set(e.entity_id, { x: cx + R * Math.cos(a), y: cy + R * Math.sin(a) });
    });
    return pos;
  }, [center.entity_id, hood.entities]);

  const edges = hood.relations.filter(
    (r) => positions.has(r.subject_entity_id) && positions.has(r.object_entity_id),
  );

  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Окрестность ${center.canonical_name}`}>
      {edges.map((r, i) => {
        const a = positions.get(r.subject_entity_id)!;
        const b = positions.get(r.object_entity_id)!;
        const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
        return (
          <g key={r.relation_id || i}>
            <line className="gedge" x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
            <text className="gedge-label" x={mx} y={my - 5} textAnchor="middle">
              {predicateRu(r.predicate)}
            </text>
          </g>
        );
      })}
      {hood.entities.map((e) => {
        const p = positions.get(e.entity_id)!;
        const isCenter = e.entity_id === center.entity_id;
        return (
          <g
            key={e.entity_id}
            className="gnode"
            style={{ transform: `translate(${p.x}px, ${p.y}px)` }}
            onClick={() => { if (!isCenter) onSelect(e); }}
          >
            <circle
              r={isCenter ? 12 : 8}
              fill={entityColor(e.entity_type)}
              fillOpacity={isCenter ? 0.95 : 0.75}
              stroke="rgba(255,255,255,0.25)"
              strokeWidth={isCenter ? 2 : 1}
            />
            <text y={isCenter ? 30 : 24} textAnchor="middle" style={isCenter ? { fontWeight: 600 } : undefined}>
              {trim(e.canonical_name, 22)}
            </text>
            <text className="gtype" y={isCenter ? 43 : 36} textAnchor="middle">
              {entityTypeRu(e.entity_type)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

const trim = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
