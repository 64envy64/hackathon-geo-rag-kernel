"""bbox-viewer surfaces: page-image endpoint (404s + serving), page metadata, and the
zero-build viewer HTML/JS being served."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.schemas.documents import Document, DocStatus
from app.store import get_store, new_id

client = TestClient(app)

# minimal valid 1x1 PNG
PNG_1x1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000002000154a24f3c0000000049454e44ae426082"
)


def _doc() -> Document:
    store = get_store()
    doc = Document(doc_id=new_id("doc"), filename="x.pdf", storage_uri="x",
                   mime_type="application/pdf", sha256=new_id("sha"), status=DocStatus.processing)
    store.save_document(doc)
    return doc


def test_page_image_404s_then_serves():
    assert client.get("/documents/nope/pages/1/image").status_code == 404   # unknown doc
    doc = _doc()
    assert client.get(f"/documents/{doc.doc_id}/pages/1/image").status_code == 404  # not rendered yet

    pdir = get_store().data_dir / "rendered" / doc.doc_id
    pdir.mkdir(parents=True, exist_ok=True)
    png = pdir / "page_0001.png"
    png.write_bytes(PNG_1x1)
    try:
        r = client.get(f"/documents/{doc.doc_id}/pages/1/image")
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/png"
        assert r.content == PNG_1x1

        meta = client.get(f"/documents/{doc.doc_id}/pages/1").json()
        assert meta["rendered"] is True
        assert meta["image_url"].endswith(f"/documents/{doc.doc_id}/pages/1/image")
    finally:
        png.unlink(missing_ok=True)


def test_page_meta_unknown_doc_404():
    assert client.get("/documents/nope/pages/1").status_code == 404


def test_viewer_html_and_assets_served():
    r = client.get("/viewer")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "Kernel" in r.text and "/ui/viewer.js" in r.text
    js = client.get("/ui/viewer.js")
    assert js.status_code == 200
    assert "openCitation" in js.text   # the click-to-highlight handler is shipped


def test_react_app_exact_path_served_when_built():
    r = client.get("/app")
    if r.status_code == 404:
        assert r.json()["detail"] == "React app is not built"
    else:
        assert r.status_code == 200
        assert "text/html" in r.headers["content-type"]
