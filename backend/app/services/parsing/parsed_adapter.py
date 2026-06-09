"""EngineResult -> ParsedDocument. Engine-AGNOSTIC: accepts results from one OR MULTIPLE
engines per page (text_ocr / table_formula / figure_vlm routes) and merges their blocks into
one normalized page. Assigns block_id/page_id/page_number and rescales normalized coords."""
from __future__ import annotations

from app.schemas.common import BBox
from app.schemas.parsed import Block, BlockType, ParsedDocument, ParsedPage

# A bake-off EngineResult-like object only needs .engine and .blocks here (duck-typed),
# so this module does not import the ocr_bakeoff package (keeps layering clean).


def _rescale(bb: BBox | None, width: int, height: int) -> BBox | None:
    if bb is None:
        return None
    if bb.coord_space == "norm_1000" and width and height:
        return bb.model_copy(update={
            "x0": bb.x0 * width / 1000.0, "y0": bb.y0 * height / 1000.0,
            "x1": bb.x1 * width / 1000.0, "y1": bb.y1 * height / 1000.0,
            "coord_space": "pixel",
        })
    return bb


# which route OWNS which block type (wins on overlap)
_OWNER = {
    BlockType.table: "table_formula", BlockType.formula: "table_formula",
    BlockType.figure: "figure_vlm", BlockType.caption: "figure_vlm",
}
_DEFAULT_OWNER = "text_ocr"
ROUTE_ORDER = ["text_ocr", "table_formula", "figure_vlm"]


def _iou(a: BBox, b: BBox) -> float:
    ix0, iy0 = max(a.x0, b.x0), max(a.y0, b.y0)
    ix1, iy1 = min(a.x1, b.x1), min(a.y1, b.y1)
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, a.x1 - a.x0) * max(0.0, a.y1 - a.y0)
    area_b = max(0.0, b.x1 - b.x0) * max(0.0, b.y1 - b.y0)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _text_jaccard(a: str, b: str) -> float:
    sa, sb = set((a or "").lower().split()), set((b or "").lower().split())
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _is_dup(b: Block, other: Block) -> bool:
    if b.bbox and other.bbox and _iou(b.bbox, other.bbox) >= 0.5:
        return True
    return _text_jaccard(b.text, other.text) >= 0.6


def parsed_page(doc_id: str, page_number: int, results_by_route: dict, width: int, height: int,
                render_dpi: int = 216, printed_page: int | None = None) -> ParsedPage:
    """Merge blocks from one or more routes. Owning route wins per type; duplicates (high bbox IoU
    or text overlap) are dropped with provenance merged into source_engines."""
    page_id = f"page_{doc_id}_{page_number:04d}"
    route_map: dict[str, str] = {}

    # collect candidates, rescaled, tagged with a 2-level priority:
    #   (0 if the block's TYPE is owned by a specialized route else 1,   -> table/figure beat paragraph
    #    0 if it came from its OWNING route else 1)                      -> real table beats misread "table"
    cands: list[tuple[tuple[int, int], Block, str]] = []
    for route in ROUTE_ORDER + [r for r in results_by_route if r not in ROUTE_ORDER]:
        res = results_by_route.get(route)
        if res is None:
            continue
        route_map[route] = getattr(res, "engine", "")
        for b in res.blocks:
            owner = _OWNER.get(b.type, _DEFAULT_OWNER)
            prio = (0 if b.type in _OWNER else 1, 0 if route == owner else 1)
            cands.append((prio, b.model_copy(update={"bbox": _rescale(b.bbox, width, height),
                                                     "source_engine": getattr(res, "engine", ""),
                                                     "source_engines": [getattr(res, "engine", "")]}), route))

    accepted: list[Block] = []
    for _, b, _route in sorted(cands, key=lambda t: t[0]):   # owned types / owner routes first
        dup = next((a for a in accepted if _is_dup(b, a)), None)
        if dup is not None:
            for e in b.source_engines:
                if e and e not in dup.source_engines:
                    dup.source_engines.append(e)
            continue
        accepted.append(b)

    # reading order: by bbox top-left when available, else stable insertion
    def key(b: Block):
        return (0, b.bbox.y0, b.bbox.x0) if b.bbox else (1, 0.0, 0.0)
    accepted.sort(key=key)

    blocks: list[Block] = []
    for order, b in enumerate(accepted):
        blocks.append(b.model_copy(update={
            "block_id": f"blk_{doc_id}_{page_number:04d}_{order:03d}",
            "page_id": page_id, "page_number": page_number, "reading_order": order,
        }))
    confs = [b.confidence for b in blocks if b.confidence]
    return ParsedPage(page_id=page_id, doc_id=doc_id, page_number=page_number, printed_page=printed_page,
                      width=width, height=height, render_dpi=render_dpi, blocks=blocks,
                      ocr_confidence=round(sum(confs) / len(confs), 3) if confs else 0.0,
                      route_map=route_map)


def build_parsed_document(doc_id: str, pages: list[ParsedPage], parser_version: str = "parser-v0",
                          route_map: dict | None = None) -> ParsedDocument:
    outline = [{"title": b.text, "level": 1 if b.type == BlockType.title else 2,
                "page_start": p.page_number}
               for p in pages for b in p.blocks if b.type in (BlockType.title, BlockType.heading)]
    return ParsedDocument(doc_id=doc_id, parser_version=parser_version, pages=pages,
                          outline=outline, route_map=route_map or {})
