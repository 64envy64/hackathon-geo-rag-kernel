// Граф знаний: при открытии сразу показывает обзор (сущности + сводки) — без «пустого» тупика.
// Клик по сущности → её окрестность (SVG с иконками типов). Поле вопроса прокладывает маршрут
// по графу к доказательствам. Каждое ребро обязано иметь источник.
import { useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent, type WheelEvent as ReactWheelEvent } from "react";
import type {
  EvidenceTarget, GraphCommunityEvidence, GraphCommunitySummary, GraphEntity, GraphRelation, Neighborhood,
} from "./api";
import {
  findEntities, graphCommunities, graphCommunitySubgraph, graphNeighborhood, graphSearch, targetFromSourceRef,
} from "./api";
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

  const graphHood = hood && hood.relations.length > 0 ? hood : null;
  const graphEntities = graphHood?.entities ?? entities;
  const shownRelations = graphHood?.relations ?? relations;
  const graphCenter = center && graphEntities.some((e) => e.entity_id === center.entity_id)
    ? center
    : pickGraphCenter(graphEntities, shownRelations);
  const empty = !loading && graphEntities.length === 0;

  const nameOf = useMemo(() => {
    const m = new Map<string, GraphEntity>();
    for (const e of graphEntities) m.set(e.entity_id, e);
    return (id: string) => m.get(id);
  }, [graphEntities]);

  function showSubgraph(nextEntities: GraphEntity[], nextRelations: GraphRelation[]) {
    setEntities(nextEntities);
    setRelations(nextRelations);
    setCenter(pickGraphCenter(nextEntities, nextRelations));
    setHood(null);
  }

  async function loadCommunityGraph(c: GraphCommunitySummary) {
    const sub = await graphCommunitySubgraph(c.community_id, 6);
    showSubgraph(sub.entities ?? [], sub.relations ?? []);
  }

  // обзор при первом открытии — граф не должен быть пустым тупиком
  async function loadOverview(notify = false) {
    setLoading(true);
    try {
      const [ents, comm] = await Promise.all([
        findEntities(undefined, undefined),
        graphCommunities(12, 6).then((r) => r.communities).catch(() => [] as GraphCommunitySummary[]),
      ]);
      setCommunities(comm);
      const rich = comm.find((c) => c.relation_count > 0);
      if (rich) await loadCommunityGraph(rich);
      else if (ents.length) showSubgraph(ents, []);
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
      let nextCommunities = g.community_summaries ?? [];
      setCommunities(nextCommunities);
      if ((g.relations ?? []).length) {
        showSubgraph(g.entities ?? [], g.relations ?? []);
        return;
      }
      if (!nextCommunities.length) {
        nextCommunities = await graphCommunities(12, 6).then((r) => r.communities).catch(() => [] as GraphCommunitySummary[]);
        setCommunities(nextCommunities);
      }
      const fallback = pickCommunityForQuestion(nextCommunities, question);
      if (fallback) {
        await loadCommunityGraph(fallback);
        return;
      }
      if ((g.entities ?? []).length) showSubgraph(g.entities ?? [], []);
      else toast("По этому вопросу в графе не нашлось сущностей", "info");
    } catch (e) {
      toast(`Ошибка поиска по графу: ${errMsg(e)}`, "error");
    } finally { setBusy(false); }
  }

  async function selectEntity(e: GraphEntity) {
    setCenter(e);
    try {
      const next = await graphNeighborhood(e.entity_id, 2);
      setHood(next.relations.length > 0 ? next : null);
      if (next.relations.length === 0) toast(`У «${e.canonical_name}» нет извлеченных связей - оставляю общий подграф`, "info");
    }
    catch (err) { setHood(null); toast(`Не удалось загрузить окрестность «${e.canonical_name}»: ${errMsg(err)}`, "error"); }
  }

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

      {!loading && graphEntities.length > 0 && (
        <>
          <div className="sources-title">Сущности · нажмите, чтобы раскрыть связи</div>
          <div style={{ display: "flex", gap: 9, flexWrap: "wrap", marginBottom: 4 }} className="fadeup">
            {graphEntities.map((e) => (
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

      {graphCenter && graphEntities.length > 0 && (
        <div className="card graph-canvas fadeup">
          <NeighborhoodSvg
            center={graphCenter}
            hood={{ entities: graphEntities, relations: shownRelations }}
            onSelect={selectEntity}
            openEvidence={openEvidence}
          />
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
            Связи {graphHood?.relations?.length ? `вокруг «${center?.canonical_name}»` : ""} · нажмите страницу для источника
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 9 }}>
            {shownRelations.map((r, i) => <RelationRow key={r.relation_id || i} r={r} nameOf={nameOf} openEvidence={openEvidence} />)}
          </div>
        </div>
      )}
    </div>
  );
}

const TYPE_PRIORITY: Record<string, number> = {
  suite: 0,
  formation: 1,
  well: 2,
  field: 3,
  parameter: 4,
  method: 5,
  location: 6,
  concept: 7,
};

function pickGraphCenter(entities: GraphEntity[], relations: GraphRelation[]): GraphEntity | null {
  if (!entities.length) return null;
  const degree = new Map<string, number>();
  for (const r of relations) {
    degree.set(r.subject_entity_id, (degree.get(r.subject_entity_id) ?? 0) + 1);
    degree.set(r.object_entity_id, (degree.get(r.object_entity_id) ?? 0) + 1);
  }
  return [...entities].sort((a, b) => (
    (degree.get(b.entity_id) ?? 0) - (degree.get(a.entity_id) ?? 0)
    || (TYPE_PRIORITY[a.entity_type] ?? 99) - (TYPE_PRIORITY[b.entity_type] ?? 99)
    || (b.confidence ?? 0) - (a.confidence ?? 0)
    || a.canonical_name.localeCompare(b.canonical_name)
  ))[0];
}

function pickCommunityForQuestion(communities: GraphCommunitySummary[], question: string): GraphCommunitySummary | null {
  if (!communities.length) return null;
  const q = question.toLowerCase();
  return [...communities].sort((a, b) => (
    communityScore(b, q) - communityScore(a, q)
    || b.relation_count - a.relation_count
    || b.entity_count - a.entity_count
  ))[0];
}

function communityScore(c: GraphCommunitySummary, lowerQuestion: string): number {
  return wordsOf(c.label).reduce((score, word) => {
    const stem = word.length > 6 ? word.slice(0, 6) : word.slice(0, 4);
    return score + (stem && lowerQuestion.includes(stem) ? 1 : 0);
  }, 0);
}

function wordsOf(text: string): string[] {
  return text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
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

/* ── force-directed SVG graph with entity-type icons, zoom + pan (no deps) ─ */

const W = 900;
const H = 560;

// Deterministic force-directed layout: spreads ALL nodes so the connected structure is readable
// (not a radial star). No deps, no Math.random — reproducible across renders.
function forceLayout(
  entities: GraphEntity[], relations: GraphRelation[], centerId: string,
): Map<string, { x: number; y: number }> {
  const ids = entities.map((e) => e.entity_id);
  const idx = new Map(ids.map((id, i) => [id, i]));
  const n = ids.length;
  const cx = W / 2, cy = H / 2;
  const pos = ids.map((_, i) => {
    // golden-angle spiral seed -> even, deterministic starting spread
    const a = i * 2.399963229728653;
    const r = 30 + 16 * Math.sqrt(i);
    return { x: cx + r * Math.cos(a), y: cy + r * Math.sin(a) };
  });
  const deg = new Array(n).fill(0);
  const links: Array<[number, number]> = [];
  for (const r of relations) {
    const s = idx.get(r.subject_entity_id), o = idx.get(r.object_entity_id);
    if (s == null || o == null || s === o) continue;
    links.push([s, o]); deg[s]++; deg[o]++;
  }
  const k = 150;                       // ideal edge length
  for (let iter = 0; iter < 320; iter++) {
    const cool = 1 - iter / 360;
    const fx = new Array(n).fill(0), fy = new Array(n).fill(0);
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      let dx = pos[i].x - pos[j].x, dy = pos[i].y - pos[j].y;
      let d2 = dx * dx + dy * dy || 0.01;
      const rep = (k * k) / d2;        // repulsion ~ 1/d
      const d = Math.sqrt(d2);
      const ux = dx / d, uy = dy / d;
      fx[i] += ux * rep; fy[i] += uy * rep; fx[j] -= ux * rep; fy[j] -= uy * rep;
    }
    for (const [s, o] of links) {       // spring attraction along edges
      const dx = pos[o].x - pos[s].x, dy = pos[o].y - pos[s].y;
      const d = Math.sqrt(dx * dx + dy * dy) || 0.01;
      const f = (d - k) / d * 0.5;
      fx[s] += dx * f; fy[s] += dy * f; fx[o] -= dx * f; fy[o] -= dy * f;
    }
    for (let i = 0; i < n; i++) {
      fx[i] += (cx - pos[i].x) * 0.012; fy[i] += (cy - pos[i].y) * 0.012;  // gravity to center
      const step = Math.min(28, Math.hypot(fx[i], fy[i])) * cool;
      const m = Math.hypot(fx[i], fy[i]) || 1;
      pos[i].x += (fx[i] / m) * step; pos[i].y += (fy[i] / m) * step;
    }
  }
  // pin the highest-degree / center node to the middle for a stable focal point
  const map = new Map<string, { x: number; y: number }>();
  ids.forEach((id, i) => map.set(id, pos[i]));
  const c = map.get(centerId);
  if (c) { const ox = cx - c.x, oy = cy - c.y; for (const p of map.values()) { p.x += ox; p.y += oy; } }
  return map;
}

// Fit the whole laid-out graph into the viewBox with padding (so all nodes are visible at start,
// regardless of node count) — robust auto-frame instead of a fixed scale.
function fitView(positions: Map<string, { x: number; y: number }>): { scale: number; tx: number; ty: number } {
  const pts = [...positions.values()];
  if (!pts.length) return { scale: 1, tx: 0, ty: 0 };
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const pad = 70;
  const gw = Math.max(1, maxX - minX), gh = Math.max(1, maxY - minY);
  const scale = Math.min(2.2, Math.max(0.45, Math.min((W - 2 * pad) / gw, (H - 2 * pad) / gh)));
  const tx = (W - (minX + maxX) * scale) / 2;
  const ty = (H - (minY + maxY) * scale) / 2;
  return { scale, tx, ty };
}

function NeighborhoodSvg({
  center, hood, onSelect, openEvidence,
}: {
  center: GraphEntity;
  hood: Neighborhood;
  onSelect: (e: GraphEntity) => void;
  openEvidence: (t: EvidenceTarget) => void;
}) {
  const [hover, setHover] = useState<string | null>(null);
  const [hoverEdge, setHoverEdge] = useState<string | null>(null);
  const [view, setView] = useState({ scale: 1, tx: 0, ty: 0 });
  const drag = useRef<{ x: number; y: number; tx: number; ty: number } | null>(null);
  const byId = useMemo(() => new Map(hood.entities.map((e) => [e.entity_id, e])), [hood.entities]);

  const relKey = hood.relations.map((r) => r.relation_id).join(",");
  const entKey = hood.entities.map((e) => e.entity_id).join(",");
  const positions = useMemo(
    () => forceLayout(hood.entities, hood.relations, center.entity_id),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [entKey, relKey, center.entity_id],
  );
  const fit = useMemo(() => fitView(positions), [positions]);
  // a new graph auto-frames to fit all nodes
  useEffect(() => { setView(fit); }, [fit]);

  const edges = hood.relations.filter((r) => positions.has(r.subject_entity_id) && positions.has(r.object_entity_id));

  function openRelation(r: GraphRelation) {
    const ref = (r.source_refs ?? [])[0];
    if (!ref) return;
    const subj = byId.get(r.subject_entity_id)?.canonical_name ?? "";
    const obj = byId.get(r.object_entity_id)?.canonical_name ?? "";
    openEvidence(targetFromSourceRef(ref, `${subj} ${predicateRu(r.predicate)} ${obj}`.trim()));
  }

  function onWheel(ev: ReactWheelEvent) {
    setView((v) => {
      const f = ev.deltaY < 0 ? 1.12 : 1 / 1.12;
      const scale = Math.min(3.5, Math.max(0.4, v.scale * f));
      return { ...v, scale };
    });
  }
  function onDown(ev: ReactMouseEvent) { drag.current = { x: ev.clientX, y: ev.clientY, tx: view.tx, ty: view.ty }; }
  function onMove(ev: ReactMouseEvent) {
    if (!drag.current) return;
    setView((v) => ({ ...v, tx: drag.current!.tx + (ev.clientX - drag.current!.x), ty: drag.current!.ty + (ev.clientY - drag.current!.y) }));
  }
  function endDrag() { drag.current = null; }
  const zoomBy = (f: number) => setView((v) => ({ ...v, scale: Math.min(3.5, Math.max(0.4, v.scale * f)) }));
  const reset = () => setView(fit);

  return (
    <div style={{ position: "relative" }}>
      <div className="graph-zoom">
        <button className="btn btn-ghost" title="Приблизить" onClick={() => zoomBy(1.2)}>+</button>
        <button className="btn btn-ghost" title="Отдалить" onClick={() => zoomBy(1 / 1.2)}>−</button>
        <button className="btn btn-ghost" title="Сбросить вид" onClick={reset}>⟳</button>
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Граф вокруг ${center.canonical_name}`}
        style={{ cursor: drag.current ? "grabbing" : "grab", touchAction: "none" }}
        onWheel={onWheel} onMouseDown={onDown} onMouseMove={onMove} onMouseUp={endDrag} onMouseLeave={endDrag}
      >
        <g transform={`translate(${view.tx} ${view.ty}) scale(${view.scale})`}>
          {edges.map((r, i) => {
            const a = positions.get(r.subject_entity_id)!;
            const b = positions.get(r.object_entity_id)!;
            const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
            const edgeId = r.relation_id || String(i);
            const hot = hoverEdge === edgeId || (hover != null && (r.subject_entity_id === hover || r.object_entity_id === hover));
            return (
              <g key={r.relation_id || i}>
                <line className={`gedge ${hot ? "hot" : ""}`} x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
                <line
                  className="gedge-hit" x1={a.x} y1={a.y} x2={b.x} y2={b.y}
                  onClick={() => openRelation(r)}
                  onMouseEnter={() => setHoverEdge(edgeId)}
                  onMouseLeave={() => setHoverEdge((h) => (h === edgeId ? null : h))}
                />
                {hot && <text className="gedge-label" x={mx} y={my - 6} textAnchor="middle">{predicateRu(r.predicate)}</text>}
              </g>
            );
          })}
          {hood.entities.map((e) => {
            const p = positions.get(e.entity_id);
            if (!p) return null;
            const isCenter = e.entity_id === center.entity_id;
            const rr = isCenter ? 27 : 21;
            const color = entityColor(e.entity_type);
            const dim = hover != null && hover !== e.entity_id
              && !edges.some((r) => (r.subject_entity_id === hover && r.object_entity_id === e.entity_id)
                || (r.object_entity_id === hover && r.subject_entity_id === e.entity_id));
            return (
              <g
                key={e.entity_id}
                className={`gnode ${isCenter ? "center" : ""}`}
                transform={`translate(${p.x} ${p.y})`}
                style={{ opacity: dim ? 0.35 : 1 }}
                onClick={() => onSelect(e)}
                onMouseEnter={() => setHover(e.entity_id)}
                onMouseLeave={() => setHover((h) => (h === e.entity_id ? null : h))}
              >
                <circle className="halo" r={rr} style={{ stroke: hover === e.entity_id || isCenter ? color : undefined }} />
                <g transform={`translate(${-(isCenter ? 11 : 9)} ${-(isCenter ? 11 : 9)})`} style={{ color }}>
                  <EntityIcon type={e.entity_type} size={isCenter ? 22 : 18} />
                </g>
                <text className="gname" y={rr + 15} textAnchor="middle">{trim(e.canonical_name, 22)}</text>
                <text className="gtype" y={rr + 29} textAnchor="middle">{entityTypeRu(e.entity_type)}</text>
              </g>
            );
          })}
        </g>
      </svg>
      <div className="graph-hint muted small">колесо — зум · тяни — двигать · клик по узлу — раскрыть связи · клик по ребру — источник</div>
    </div>
  );
}

const trim = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
