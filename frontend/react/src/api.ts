// Typed API client. Absolute paths so it works whether served at /app or via the dev proxy.

export interface BBox {
  x0: number; y0: number; x1: number; y1: number;
  granularity?: string; render_dpi?: number; coord_space?: string;
}

export interface Citation {
  citation_id: string; doc_id: string; filename?: string; page_number: number;
  chunk_id?: string | null; quote?: string; bbox?: BBox | null; bboxes?: BBox[];
}

export interface Fact {
  fact_id: string; parameter: string; value: string; raw_value?: string; unit?: string | null;
  doc_id: string; page_number: number; bbox?: BBox | null; source_text?: string;
}

export interface RetrievalTrace {
  route: string; retrieved: number; reranked: number;
  reranker_model_id?: string; rerank_candidate_cap?: number; facts?: Fact[];
}

export type GroundingStatus = "grounded" | "partially_grounded" | "insufficient_evidence";

export interface Answer {
  answer_id: string; question: string; answer: string;
  citations: Citation[]; grounding_status: GroundingStatus; grounding_score: number;
  confidence: number; inference_mode: string; egress: string;
  route_receipt_id?: string | null; trace?: RetrievalTrace | null;
}

export type QueryMode = "auto" | "fast" | "accurate";

export async function query(question: string, mode: QueryMode = "auto", topK = 8): Promise<Answer> {
  const r = await fetch("/query", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, mode, top_k: topK, include_trace: true }),
  });
  if (!r.ok) throw new Error(`/query ${r.status}`);
  return r.json();
}

export function pageImageUrl(docId: string, page: number): string {
  return `/documents/${encodeURIComponent(docId)}/pages/${page}/image`;
}

export async function inferenceMode(): Promise<string> {
  try {
    const d = await fetch("/health/dependencies").then((x) => x.json());
    return d.inference_mode as string;
  } catch {
    return "unknown";
  }
}

// A citation or a fact, normalized to a clickable evidence region.
export interface Evidence {
  docId: string; page: number; bbox?: BBox | null; bboxes: BBox[]; quote: string; label: string; isFact: boolean;
}

export function evidenceFromAnswer(a: Answer): Evidence[] {
  const out: Evidence[] = [];
  for (const c of a.citations || []) {
    const boxes = c.bboxes && c.bboxes.length ? c.bboxes : c.bbox ? [c.bbox] : [];
    if (!boxes.length) continue;
    out.push({ docId: c.doc_id, page: c.page_number, bbox: c.bbox ?? null, bboxes: boxes,
               quote: c.quote || "", label: `${shortDoc(c.doc_id)} · стр.${c.page_number}`, isFact: false });
  }
  for (const f of a.trace?.facts || []) {
    if (!f.bbox) continue;
    out.push({ docId: f.doc_id, page: f.page_number, bbox: f.bbox, bboxes: [f.bbox],
               quote: f.source_text || "", isFact: true,
               label: `ФАКТ ${f.parameter}=${f.raw_value || f.value}${f.unit || ""} · стр.${f.page_number}` });
  }
  return out;
}

const shortDoc = (id: string) => (id || "").replace(/^doc_/, "").slice(0, 8);
