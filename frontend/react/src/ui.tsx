// Shared UI atoms: RU labels, status chips, grounding badges, formatters.
import type { DocStatus, GroundingStatus, JobStage } from "./api";

/* ── RU dictionaries ───────────────────────────────────── */

export const STAGE_RU: Record<JobStage, string> = {
  queued: "В очереди",
  render: "Рендеринг страниц",
  ocr: "Распознавание (OCR)",
  layout: "Анализ разметки",
  chunk: "Сегментация",
  ner: "Извлечение сущностей",
  embed: "Векторизация",
  graph: "Построение графа",
  done: "Готово",
  failed: "Ошибка",
};

export const DOC_STATUS_RU: Record<DocStatus, { label: string; cls: string }> = {
  uploaded: { label: "Загружен", cls: "neutral" },
  processing: { label: "Обработка…", cls: "warn" },
  indexed: { label: "Проиндексирован", cls: "ok" },
  failed: { label: "Ошибка", cls: "bad" },
};

export const GROUNDING_RU: Record<GroundingStatus, { label: string; cls: string; icon: string }> = {
  grounded: { label: "Подтверждено источниками", cls: "ok", icon: "🟢" },
  partially_grounded: { label: "Частично подтверждено", cls: "warn", icon: "🟡" },
  insufficient_evidence: { label: "Недостаточно данных", cls: "bad", icon: "🔴" },
};

export const ENTITY_TYPE_RU: Record<string, string> = {
  field: "месторождение",
  well: "скважина",
  formation: "пласт",
  suite: "свита",
  horizon: "горизонт",
  reservoir: "залежь",
  lithology: "порода",
  parameter: "параметр",
  method: "метод",
  location: "регион",
  organization: "организация",
  concept: "термин",
  unknown: "прочее",
};

export const ENTITY_COLORS: Record<string, string> = {
  field: "#d97842",
  well: "#7c9cff",
  formation: "#5fbf8f",
  suite: "#b58ae6",
  horizon: "#5fb8c9",
  reservoir: "#d9a441",
  lithology: "#a3a36b",
  parameter: "#c97ca8",
  method: "#8fa8bf",
  location: "#6faf9f",
  organization: "#bf8f6f",
  concept: "#9a9aa8",
  unknown: "#6f6f78",
};

export const PREDICATE_RU: Record<string, string> = {
  FIELD_CONTAINS_WELL: "содержит скважину",
  WELL_INTERSECTS_FORMATION: "вскрывает пласт",
  FORMATION_PART_OF_SUITE: "входит в свиту",
  HAS_PARAMETER: "имеет параметр",
  LOCATED_IN: "расположен в",
  STUDIED_BY: "изучен методом",
  MENTIONS: "упоминает",
};

export const entityColor = (t: string) => ENTITY_COLORS[t] ?? ENTITY_COLORS.unknown;
export const entityTypeRu = (t: string) => ENTITY_TYPE_RU[t] ?? t;
export const predicateRu = (p: string) => PREDICATE_RU[p] ?? p.toLowerCase().split("_").join(" ");

/* ── formatters ────────────────────────────────────────── */

export function formatBytes(n: number): string {
  if (!n || n <= 0) return "—";
  if (n < 1024) return `${n} Б`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} КБ`;
  return `${(n / 1024 / 1024).toFixed(1)} МБ`;
}

export function errMsg(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/* ── atoms ─────────────────────────────────────────────── */

export function StatusChip({ status }: { status: DocStatus }) {
  const s = DOC_STATUS_RU[status] ?? { label: status, cls: "neutral" };
  return (
    <span className={`chip ${s.cls}`}>
      {status === "processing" && <span className="spinner" style={{ width: 9, height: 9, borderWidth: 1.5 }} />}
      {s.label}
    </span>
  );
}

export function GroundingBadge({ status, score }: { status: GroundingStatus; score?: number }) {
  const g = GROUNDING_RU[status] ?? GROUNDING_RU.partially_grounded;
  return (
    <span className={`chip ${g.cls}`} title={score != null ? `grounding score: ${score.toFixed(2)}` : undefined}>
      {g.icon} {g.label}
      {score != null && <span style={{ opacity: 0.65 }}>· {score.toFixed(2)}</span>}
    </span>
  );
}
