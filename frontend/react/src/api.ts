// Typed API client. Absolute paths so it works whether served at /app or via the dev proxy.
// Optional X-API-Key is read from localStorage("kernel_api_key") — auth is off by default.

/* ── shared ─────────────────────────────────────────────── */

export interface BBox {
  x0: number; y0: number; x1: number; y1: number;
  granularity?: string; render_dpi?: number; coord_space?: string; // pixel | norm_1000
}

export interface SourceRef {
  doc_id: string; page_number: number; chunk_id?: string | null;
  bbox?: BBox | null; quote?: string | null;
}

function authHeaders(json = false): Record<string, string> {
  const h: Record<string, string> = {};
  if (json) h["Content-Type"] = "application/json";
  try {
    const k = window.localStorage.getItem("kernel_api_key");
    if (k) h["X-API-Key"] = k;
  } catch { /* storage unavailable — anonymous mode */ }
  return h;
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    let detail = "";
    try { detail = String((await r.json()).detail ?? ""); } catch { /* non-JSON error body */ }
    throw new Error(detail || `HTTP ${r.status} (${path})`);
  }
  return r.json() as Promise<T>;
}

/* ── query / answers ────────────────────────────────────── */

export interface Citation {
  citation_id: string; doc_id: string; filename?: string; page_number: number;
  chunk_id?: string | null; quote?: string; bbox?: BBox | null; bboxes?: BBox[];
  chunk_type?: string;  // text | table | figure_caption | formula | mixed (UI labels figures)
}

export interface Claim {
  claim_text: string; citation_ids: string[]; supported?: boolean;
}

export interface Fact {
  fact_id: string; parameter: string; value: string; raw_value?: string; unit?: string | null;
  doc_id: string; page_number: number; bbox?: BBox | null; source_text?: string;
}

export interface RetrievedChunk {
  chunk_id: string; doc_id: string; page_number: number; score: number;
  text?: string; text_preview?: string; bbox?: BBox | null; bboxes?: BBox[]; source?: string;
}

export interface GraphCommunityEvidence {
  relation_id: string; doc_id: string; page_number: number; bbox?: BBox | null; quote?: string | null;
}

export interface GraphCommunitySummary {
  community_id: string; label: string; method: string; summary: string;
  entity_count: number; relation_count: number;
  entity_type_counts?: Record<string, number>;
  entity_ids?: string[]; relation_ids?: string[];
  evidence?: GraphCommunityEvidence[];
}

export interface RetrievalTrace {
  route: string; retrieved: number; reranked: number;
  reranker_model_id?: string; rerank_candidate_cap?: number;
  candidates?: RetrievedChunk[]; facts?: Fact[];
  subgraph?: { entities?: unknown[]; relations?: unknown[]; community_summaries?: GraphCommunitySummary[] };
  query_plan?: Record<string, unknown>;
}

export type GroundingStatus = "grounded" | "partially_grounded" | "insufficient_evidence";
export type QueryMode = "auto" | "fast" | "accurate";

export interface Answer {
  answer_id: string; question: string; answer: string;
  claims?: Claim[]; citations: Citation[];
  grounding_status: GroundingStatus; grounding_score: number;
  confidence: number; inference_mode: string; egress: string;
  route_receipt_id?: string | null; trace?: RetrievalTrace | null;
}

// The exact deterministic abstention copy emitted by the backend.
export const ABSTENTION_RU = "Недостаточно информации в предоставленных источниках.";

export function query(question: string, mode: QueryMode = "auto", topK = 8, docIds: string[] = []): Promise<Answer> {
  const filters = docIds.length ? { doc_ids: docIds } : undefined;
  return http<Answer>("/query", {
    method: "POST",
    headers: authHeaders(true),
    body: JSON.stringify({ question, mode, top_k: topK, include_trace: true, filters }),
  });
}

/* ── documents / upload / jobs ──────────────────────────── */

export type DocStatus = "uploaded" | "processing" | "indexed" | "failed";

export interface DocumentInfo {
  doc_id: string; filename: string; mime_type: string;
  file_size_bytes: number; page_count: number; status: DocStatus;
}

export interface UploadResponse {
  doc_id: string; job_id: string; status: DocStatus; deduplicated: boolean;
}

export type JobStage =
  | "queued" | "render" | "ocr" | "layout" | "chunk"
  | "ner" | "embed" | "graph" | "done" | "failed";

export interface JobEvent {
  stage: JobStage; page?: number | null; pages_total?: number | null;
  progress: number; message?: string;
}

export interface Job {
  job_id: string; doc_id: string; stage: JobStage; progress: number;
  events: JobEvent[]; warnings?: string[]; error?: string | null;
}

export function listDocuments(): Promise<DocumentInfo[]> {
  return http<DocumentInfo[]>("/documents");
}

export function uploadDocument(file: File): Promise<UploadResponse> {
  const form = new FormData();
  form.append("file", file, file.name);
  // no Content-Type — the browser sets the multipart boundary itself
  return http<UploadResponse>("/documents", { method: "POST", headers: authHeaders(), body: form });
}

export function getJob(jobId: string): Promise<Job> {
  return http<Job>(`/jobs/${encodeURIComponent(jobId)}`);
}

export function pageImageUrl(docId: string, page: number): string {
  return `/documents/${encodeURIComponent(docId)}/pages/${page}/image`;
}

export interface PageMeta {
  doc_id: string; page_number: number; image_url: string;
  rendered?: boolean; width?: number; height?: number;
}

export function pageMeta(docId: string, page: number): Promise<PageMeta> {
  return http<PageMeta>(`/documents/${encodeURIComponent(docId)}/pages/${page}`);
}

/* ── graph ──────────────────────────────────────────────── */

export interface GraphEntity {
  entity_id: string; canonical_name: string; entity_type: string;
  aliases?: string[]; doc_id?: string; confidence?: number;
}

export interface GraphRelation {
  relation_id?: string; predicate: string;
  subject_entity_id: string; object_entity_id: string;
  qualifiers?: Record<string, string>; source_refs: SourceRef[];
}

export interface GraphEvidence {
  doc_id: string; page_number: number; quote?: string; bbox?: BBox | null;
}

export interface GraphSearchResult {
  entities: GraphEntity[]; relations: GraphRelation[]; evidence: GraphEvidence[];
  community_summaries?: GraphCommunitySummary[];
}

export interface Neighborhood { entities: GraphEntity[]; relations: GraphRelation[]; }

export interface GraphCommunitySubgraph {
  community: GraphCommunitySummary;
  entities: GraphEntity[];
  relations: GraphRelation[];
}

export function graphSearch(question: string, docIds: string[] = []): Promise<GraphSearchResult> {
  const filters = docIds.length ? { doc_ids: docIds } : undefined;
  return http<GraphSearchResult>("/graph/search", {
    method: "POST",
    headers: authHeaders(true),
    body: JSON.stringify({ question, filters }),
  });
}

export function graphNeighborhood(entityId: string, depth = 1): Promise<Neighborhood> {
  return http<Neighborhood>(`/graph/neighborhood/${encodeURIComponent(entityId)}?depth=${depth}`);
}

export function graphCommunities(limit = 20, depth = 4): Promise<{ method: string; communities: GraphCommunitySummary[] }> {
  return http<{ method: string; communities: GraphCommunitySummary[] }>(`/graph/communities?limit=${limit}&depth=${depth}`);
}

export function graphCommunitySubgraph(communityId: string, depth = 4): Promise<GraphCommunitySubgraph> {
  return http<GraphCommunitySubgraph>(`/graph/communities/${encodeURIComponent(communityId)}/subgraph?depth=${depth}`);
}

export function findEntities(name?: string, type?: string): Promise<GraphEntity[]> {
  const p = new URLSearchParams();
  if (name) p.set("name", name);
  if (type) p.set("type", type);
  return http<GraphEntity[]>(`/graph/entities?${p.toString()}`);
}

/* ── health / readiness ─────────────────────────────────── */

export interface HealthDeps {
  inference_mode?: string; no_network?: boolean; egress_allowed?: boolean;
  dependencies?: Record<string, string>;
  [k: string]: unknown;
}

export function healthDependencies(): Promise<HealthDeps> {
  return http<HealthDeps>("/health/dependencies");
}

// /readiness/models is being extended in parallel — treat the shape as open and render
// whatever keys exist (model ids + stub flags).
export function readinessModels(): Promise<Record<string, unknown>> {
  return http<Record<string, unknown>>("/readiness/models");
}

/* ── evidence panel target (shared by chat + graph) ─────── */

export interface EvidenceTarget {
  docId: string; page: number;
  bbox?: BBox | null; bboxes: BBox[];
  quote: string; title: string;
}

export function targetFromCitation(c: Citation): EvidenceTarget {
  const boxes = c.bboxes && c.bboxes.length ? c.bboxes : c.bbox ? [c.bbox] : [];
  return {
    docId: c.doc_id, page: c.page_number, bbox: c.bbox ?? null, bboxes: boxes,
    quote: c.quote || "",
    title: `${c.filename || shortDoc(c.doc_id)} · PDF стр. ${c.page_number}`,
  };
}

export function targetFromSourceRef(r: SourceRef, label = ""): EvidenceTarget {
  return {
    docId: r.doc_id, page: r.page_number, bbox: r.bbox ?? null,
    bboxes: r.bbox ? [r.bbox] : [],
    quote: r.quote || "",
    title: `${label || shortDoc(r.doc_id)} · PDF стр. ${r.page_number}`,
  };
}

export const shortDoc = (id: string) => (id || "").replace(/^doc_/, "").slice(0, 8);
