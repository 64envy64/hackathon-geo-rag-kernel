"""Layout-aware chunker: ParsedDocument -> child/parent Chunks (plan §8).
- child ~320 tok / 64 overlap (retrieval precision), parent ~1300 tok (generation context)
- tables/figures/formulas kept whole as their own child
- section_path carried + prefixed into embedded text
- deterministic chunk_id (idempotent)
Citations stay sharp: each child carries bbox_refs from its source blocks.
"""
from __future__ import annotations

import hashlib
import re

from app.schemas.chunks import BBoxRef, Chunk
from app.schemas.parsed import Block, BlockType, ParsedDocument

from .token_count import HeuristicTokenCounter

CHUNKER_VERSION = "chunker-v0"
_STANDALONE = {BlockType.table, BlockType.figure, BlockType.formula, BlockType.caption}


class ChunkConfig:
    child_target = 320
    child_max = 384
    overlap_blocks = 1     # block-level overlap between text children
    parent_max = 1300


def _norm(text: str) -> str:
    return " ".join((text or "").split()).lower()


def _hash(s: str) -> str:
    return hashlib.blake2b(s.encode("utf-8"), digest_size=16).hexdigest()


def _bbox_refs(blocks: list[Block]) -> list[BBoxRef]:
    return [BBoxRef(page_number=b.page_number, bbox=b.bbox, text=b.text[:240]) for b in blocks if b.bbox]


def _segments(text: str, counter, max_tok: int):
    """Yield sub-strings each <= max_tok. Sentence-first; a sentence (or a punctuation-free OCR
    block, which is ONE 'sentence') larger than max_tok falls back to word windows."""
    for sent in re.split(r"(?<=[.!?…])\s+", (text or "").strip()):
        if not sent:
            continue
        if counter.count(sent) <= max_tok:
            yield sent
            continue
        cur: list[str] = []
        tok = 0
        for w in sent.split():
            wt = counter.count(w)
            if cur and tok + wt > max_tok:
                yield " ".join(cur)
                cur, tok = [], 0
            cur.append(w)
            tok += wt
        if cur:
            yield " ".join(cur)


def _chunk_type(blocks: list[Block]) -> str:
    types = {b.type for b in blocks}
    if BlockType.table in types:
        return "table"
    if BlockType.figure in types or BlockType.caption in types:
        return "figure_caption"
    if BlockType.formula in types:
        return "formula"
    return "mixed" if len(types) > 1 else "text"


def chunk_document(parsed: ParsedDocument, cfg: ChunkConfig | None = None,
                   counter=None, tenant_id: str = "default", index_version: str = "v0",
                   generation_id: str = "") -> list[Chunk]:
    cfg = cfg or ChunkConfig()
    counter = counter or HeuristicTokenCounter()

    # 1) flatten blocks with running section_path
    elements: list[tuple[Block, tuple[str, ...]]] = []
    path: list[str] = []
    for page in parsed.pages:
        for b in page.blocks:
            if b.type == BlockType.title:
                path = [b.text.strip()]
            elif b.type == BlockType.heading:
                path = (path[:1] + [b.text.strip()]) if path else [b.text.strip()]
            elements.append((b, tuple(path)))

    chunks: list[Chunk] = []

    # 2) group into parents by section change or token budget
    parent: list[Block] = []
    parent_path: tuple[str, ...] | None = None

    def flush():
        nonlocal parent, parent_path
        if not parent:
            return
        pid = f"par_{parsed.doc_id}_{_hash(parsed.doc_id + '|'.join(b.block_id for b in parent))[:12]}"
        sp = list(parent_path or ())
        _emit_children(parent, sp, pid, parsed, cfg, counter, tenant_id, index_version,
                       generation_id, chunks)
        # parent chunk (context container; not embedded)
        ptext = "\n\n".join(b.text for b in parent if b.text)
        chunks.append(Chunk(
            chunk_id=pid, doc_id=parsed.doc_id, tenant_id=tenant_id,
            page_start=parent[0].page_number, page_end=parent[-1].page_number,
            block_ids=[b.block_id for b in parent], chunk_type="parent",
            text=ptext, markdown=ptext, token_count=counter.count(ptext),
            section_path=sp, bbox_refs=_bbox_refs(parent), parent_id=None, is_child=False,
            chunk_text_hash=_hash(_norm(ptext)), chunker_version=CHUNKER_VERSION,
            index_version=index_version, generation_id=generation_id,
            parser_version=parsed.parser_version,
        ))
        parent = []

    cur_tokens = 0
    for b, sp in elements:
        t = counter.count(b.text)
        if parent_path is None:
            parent_path = sp
        if (sp != parent_path or cur_tokens + t > cfg.parent_max) and parent:
            flush()
            cur_tokens = 0
            parent_path = sp
        parent.append(b)
        cur_tokens += t
    flush()
    return chunks


def _emit_children(parent: list[Block], section_path: list[str], parent_id: str,
                   parsed: ParsedDocument, cfg: ChunkConfig, counter, tenant_id: str,
                   index_version: str, generation_id: str, out: list[Chunk]) -> None:
    cur: list[Block] = []
    cur_tokens = 0

    def make(blocks: list[Block], text_override: str | None = None, sub: int = 0) -> None:
        if not blocks:
            return
        text = text_override if text_override is not None else "\n".join(b.text for b in blocks if b.text)
        if not (text or "").strip() and not any(b.table_html for b in blocks):
            return                                       # skip degenerate empty children
        prefix = (" > ".join(section_path) + "\n") if section_path else ""
        ctype = _chunk_type(blocks)
        norm = _norm(text)
        # `sub` disambiguates split sub-pieces of ONE block so identical-text pieces don't
        # collide to the same content-addressed id (which would drop chunks on upsert).
        base_block = blocks[0].block_id if sub == 0 else f"{blocks[0].block_id}#{sub}"
        cid = "chunk_" + _hash(f"{parsed.doc_id}|{blocks[0].page_number}|{base_block}|"
                              f"{CHUNKER_VERSION}|{_hash(norm)}")[:16]
        out.append(Chunk(
            chunk_id=cid, doc_id=parsed.doc_id, tenant_id=tenant_id,
            page_start=min(b.page_number for b in blocks),
            page_end=max(b.page_number for b in blocks),
            block_ids=[b.block_id for b in blocks], chunk_type=ctype,
            text=prefix + text, markdown=prefix + text, token_count=counter.count(text),
            section_path=section_path, bbox_refs=_bbox_refs(blocks),
            parent_id=parent_id, is_child=True, chunk_text_hash=_hash(norm),
            chunker_version=CHUNKER_VERSION, index_version=index_version,
            generation_id=generation_id, parser_version=parsed.parser_version,
            metadata={"contains_table": ctype == "table", "contains_figure": ctype == "figure_caption",
                      "contains_formula": ctype == "formula",
                      "ocr_confidence": round(sum(b.confidence for b in blocks) / len(blocks), 3)},
        ))

    def split_oversized(b: Block) -> None:
        """A single text block bigger than child_max -> sentence-packed sub-children, each
        carrying the SAME block_id/bbox so citations still resolve to the source block."""
        piece: list[str] = []
        piece_tok = 0
        sub_i = 0
        for seg in _segments(b.text, counter, cfg.child_max):   # segments already <= child_max
            st = counter.count(seg)
            if piece and piece_tok + st > cfg.child_max:
                make([b], text_override=" ".join(piece), sub=sub_i)
                sub_i += 1
                piece, piece_tok = [], 0
            piece.append(seg)
            piece_tok += st
        make([b], text_override=" ".join(piece), sub=sub_i)

    for b in parent:
        if b.type in _STANDALONE:
            make(cur)                                    # close any open text child
            cur, cur_tokens = [], 0
            make([b])                                    # standalone whole-block child
            continue
        t = counter.count(b.text)
        if t > cfg.child_max:                             # single block too big -> split it
            make(cur)
            cur, cur_tokens = [], 0
            split_oversized(b)
            continue
        if cur and cur_tokens + t > cfg.child_max:
            make(cur)
            cur = cur[-cfg.overlap_blocks:] if cfg.overlap_blocks else []   # block-level overlap
            cur_tokens = sum(counter.count(x.text) for x in cur)
        cur.append(b)
        cur_tokens += t
    make(cur)
