"""Engine-agnostic downstream spine (no real OCR): ParsedDocument adapter -> chunker ->
hybrid index -> retrieval. Deterministic."""
from __future__ import annotations

from app.schemas.chunks import BBoxRef
from app.schemas.common import BBox
from app.schemas.parsed import Block, BlockType, ParsedDocument, ParsedPage
from app.services.chunking.chunker import chunk_document
from app.services.indexing.embedder import StubEmbedder
from app.services.indexing.index import InMemoryHybridIndex
from app.services.ocr_bakeoff.engines.base import EngineResult
from app.services.parsing.parsed_adapter import build_parsed_document, parsed_page


def test_parsed_adapter_assigns_ids_and_rescales_norm_coords():
    res = EngineResult(engine="deepseek-ocr-2", available=True, blocks=[
        Block(type=BlockType.paragraph, text="привет",
              bbox=BBox(x0=500, y0=500, x1=600, y1=600, coord_space="norm_1000"), reading_order=0),
    ])
    page = parsed_page("doc1", 7, {"text_ocr": res}, width=2000, height=1000)
    b = page.blocks[0]
    assert b.block_id and b.page_id == "page_doc1_0007" and b.page_number == 7
    assert b.bbox.coord_space == "pixel"
    assert b.bbox.x0 == 1000.0 and b.bbox.y0 == 500.0   # rescaled from norm_1000
    assert page.route_map["text_ocr"] == "deepseek-ocr-2"


def _doc() -> ParsedDocument:
    blocks = [
        Block(block_id="b0", page_id="p", page_number=1, type=BlockType.heading, text="Коллекторские свойства", reading_order=0),
        Block(block_id="b1", page_id="p", page_number=1, type=BlockType.paragraph,
              text="Пористость коллектора составляет восемнадцать процентов в среднем.",
              bbox=BBox(x0=0, y0=0, x1=10, y1=10), reading_order=1),
        Block(block_id="b2", page_id="p", page_number=1, type=BlockType.table,
              text="Пласт | Пористость | Проницаемость", table_html="<table></table>",
              bbox=BBox(x0=0, y0=20, x1=10, y1=30), reading_order=2),
    ]
    page = ParsedPage(page_id="p", doc_id="doc1", page_number=1, width=100, height=100, blocks=blocks)
    return build_parsed_document("doc1", [page])


def test_chunker_is_deterministic_and_layout_aware():
    a = chunk_document(_doc())
    b = chunk_document(_doc())
    assert [c.chunk_id for c in a] == [c.chunk_id for c in b]   # idempotent
    children = [c for c in a if c.is_child]
    assert any(c.chunk_type == "table" for c in children)        # table kept whole as own child
    assert all("Коллекторские свойства" in c.section_path for c in children)  # section_path carried
    assert any(c.chunk_type == "parent" or not c.is_child for c in a)         # parent emitted


def _doc_with(text: str, doc_id: str = "docR") -> ParsedDocument:
    blocks = [Block(block_id="b0", page_id="p", page_number=1, type=BlockType.paragraph,
                    text=text, bbox=BBox(x0=0, y0=0, x1=10, y1=10), reading_order=0)]
    page = ParsedPage(page_id="p", doc_id=doc_id, page_number=1, width=100, height=100, blocks=blocks)
    return build_parsed_document(doc_id, [page])


def test_reingest_replaces_stale_chunks():  # P1: even with a STABLE caller index_version
    from app.services.indexing.build import index_parsed_document
    from app.services.indexing.index import get_index
    # Pass the SAME index_version both times — the dangerous case. Activation must key on the
    # internal unique generation_id, NOT index_version, so the old generation is still retired.
    n1 = index_parsed_document(_doc_with("пористость составляет восемнадцать процентов"), index_version="v1")
    n2 = index_parsed_document(_doc_with("пористость составляет двадцать процентов"), index_version="v1")
    assert get_index().count() == n2 == n1   # only the latest generation active (no accumulation)


def test_qdrant_inmemory_full_roundtrip():  # P1/P2: real drop-in, not just upsert
    import pytest
    pytest.importorskip("qdrant_client")
    from app.services.indexing.embedder import StubEmbedder
    from app.services.indexing.index import QdrantHybridIndex
    emb = StubEmbedder()
    idx = QdrantHybridIndex(location=":memory:", collection="t", dense_dim=emb.dim)  # dim matches embedder
    children = [c for c in chunk_document(_doc(), generation_id="g1") if c.is_child]
    dense, sparse = emb.embed([c.text for c in children])
    assert idx.upsert(children, dense, sparse) == len(children)          # UUID ids accepted (P1-B)
    qd, qs = emb.embed_query("пористость коллектора")
    hits = idx.search(qd, qs, k=3)
    assert hits and hits[0].chunk_id.startswith("chunk_")               # original chunk_id, not UUID
    assert idx.count() == len(children)
    idx.deactivate_document_except("doc1", "g2")                         # retire all of g1 (doc_id=doc1)
    assert idx.count() == 0


def test_oversized_block_is_split():  # P2 regression (+ collision regression)
    from app.services.chunking.chunker import ChunkConfig
    from app.services.indexing.build import index_parsed_document
    from app.services.indexing.index import get_index
    # IDENTICAL sentences — the worst case for chunk_id collisions on split sub-pieces.
    long_text = "Предложение про коллектор номер один. " * 120
    blocks = [Block(block_id="b0", page_id="p", page_number=1, type=BlockType.paragraph,
                    text=long_text, bbox=BBox(x0=0, y0=0, x1=10, y1=10), reading_order=0)]
    page = ParsedPage(page_id="p", doc_id="docB", page_number=1, width=100, height=100, blocks=blocks)
    doc = build_parsed_document("docB", [page])
    children = [c for c in chunk_document(doc) if c.is_child]
    assert len(children) >= 2                                   # the giant block was split
    assert all(c.token_count <= ChunkConfig.child_max + 40 for c in children)  # no ~2x blowout
    assert all(c.block_ids == ["b0"] for c in children)         # citations still resolve to source block
    assert len({c.chunk_id for c in children}) == len(children)  # NO id collisions
    n = index_parsed_document(doc)
    assert get_index().count() == n == len(children)            # every child survives upsert (no silent drop)


def test_punctuation_free_block_is_word_window_split():  # P1: OCR scans often have no periods
    long_text = "слово " * 900   # 900 words, ZERO punctuation -> one 'sentence'
    blocks = [Block(block_id="b0", page_id="p", page_number=1, type=BlockType.paragraph,
                    text=long_text, bbox=BBox(x0=0, y0=0, x1=10, y1=10), reading_order=0)]
    page = ParsedPage(page_id="p", doc_id="docW", page_number=1, width=100, height=100, blocks=blocks)
    from app.services.chunking.chunker import ChunkConfig
    children = [c for c in chunk_document(build_parsed_document("docW", [page])) if c.is_child]
    assert len(children) >= 4                                    # split despite no punctuation
    assert all(c.token_count <= ChunkConfig.child_max + 40 for c in children)
    assert len({c.chunk_id for c in children}) == len(children)  # still no collisions


def test_hybrid_index_retrieves_relevant_chunk():
    chunks = [c for c in chunk_document(_doc()) if c.is_child]
    emb = StubEmbedder()
    dense, sparse = emb.embed([c.text for c in chunks])
    idx = InMemoryHybridIndex()
    idx.upsert(chunks, dense, sparse)
    qd, qs = emb.embed_query("какая пористость коллектора")
    hits = idx.search(qd, qs, k=3)
    assert hits, "hybrid search returned nothing"
    top = hits[0]                                    # SearchHit
    assert "пористость" in top.text.lower()
    assert top.bbox_refs and top.bbox_refs[0].page_number == 1  # local citation target


def test_multi_route_merge_dedups_and_keeps_provenance():  # P1
    from app.services.ocr_bakeoff.engines.base import EngineResult
    same = "Пористость коллектора восемнадцать процентов"
    b_text = Block(type=BlockType.paragraph, text=same, bbox=BBox(x0=0, y0=0, x1=100, y1=20), reading_order=0)
    b_dup = Block(type=BlockType.paragraph, text=same, bbox=BBox(x0=1, y0=1, x1=101, y1=21), reading_order=0)
    page = parsed_page("docM", 1,
                       {"text_ocr": EngineResult(engine="tesseract-rus", available=True, blocks=[b_text]),
                        "figure_vlm": EngineResult(engine="qwen-vl", available=True, blocks=[b_dup])},
                       width=200, height=100)
    assert len(page.blocks) == 1                                   # duplicate merged (high IoU)
    assert {"tesseract-rus", "qwen-vl"} <= set(page.blocks[0].source_engines)  # provenance merged


def test_owner_route_wins_over_text_paragraph():  # P1-A: structured block must beat the text dump
    from app.services.ocr_bakeoff.engines.base import EngineResult
    b_table = Block(type=BlockType.table, text="Пласт Пористость", table_html="<table></table>",
                    bbox=BBox(x0=0, y0=0, x1=100, y1=20), reading_order=0)
    b_para = Block(type=BlockType.paragraph, text="Пласт Пористость",
                   bbox=BBox(x0=1, y0=1, x1=101, y1=21), reading_order=0)
    page = parsed_page("docT", 1,
                       {"text_ocr": EngineResult(engine="tesseract-rus", available=True, blocks=[b_para]),
                        "table_formula": EngineResult(engine="mineru2.5", available=True, blocks=[b_table])},
                       width=200, height=100)
    assert len(page.blocks) == 1
    assert page.blocks[0].type == BlockType.table            # table won, not the paragraph
    assert page.blocks[0].table_html == "<table></table>"    # structured payload preserved


def test_qdrant_point_id_is_deterministic_uuid():  # P1-B
    import uuid as _uuid
    from app.services.indexing.index import _point_id
    pid = _point_id("chunk_af13af356413e957")
    _uuid.UUID(pid)                                          # valid UUID (Qdrant accepts it)
    assert _point_id("chunk_x") == _point_id("chunk_x")     # deterministic -> re-ingest overwrites


def test_pick_citation_bbox_by_query_overlap():  # P2
    from app.services.retrieval.retriever import _pick_bbox
    refs = [BBoxRef(page_number=1, bbox=BBox(x0=0, y0=0, x1=1, y1=1), text="пористость пласта"),
            BBoxRef(page_number=1, bbox=BBox(x0=9, y0=9, x1=10, y1=10), text="нефтенасыщенность скважины")]
    chosen = _pick_bbox(set("какая нефтенасыщенность здесь".split()), refs)
    assert chosen == refs[1].bbox                                  # picks the overlapping region, not refs[0]


def test_qdrant_index_satisfies_protocol():  # P1/P2: real drop-in interface
    from app.services.indexing.index import InMemoryHybridIndex, IndexProtocol, QdrantHybridIndex
    assert isinstance(InMemoryHybridIndex(), IndexProtocol)
    for m in ("upsert", "search", "deactivate_document_except", "count"):
        assert callable(getattr(QdrantHybridIndex, m, None)), f"Qdrant missing {m}"
