from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.parsed import Block


class EngineResult(BaseModel):
    """The fixed adapter contract every engine returns (per the bake-off spec).
    `blocks` are downstream-ready normalized Blocks (text/type/bbox/reading_order/confidence)
    so the ParsedDocument adapter is engine-agnostic."""
    engine: str
    available: bool                       # operational status on THIS machine
    unavailable_reason: str = ""
    model_revision: str = "unknown"
    text: str = ""
    markdown: str = ""
    blocks: list[Block] = Field(default_factory=list)
    bboxes: list[dict] = Field(default_factory=list)    # [{bbox, granularity}] — gate summary
    tables: list[dict] = Field(default_factory=list)    # [{html|cells, bbox}]
    latency_ms: int = 0
    error: str | None = None

    def bbox_granularities(self) -> set[str]:
        g = {b.get("granularity", "block") for b in self.bboxes}
        for blk in self.blocks:
            if blk.bbox is not None:
                g.add(blk.bbox.granularity)
        if self.tables:
            g.add("table")
        return g


class BaseEngine:
    name = "base"

    def availability(self) -> tuple[bool, str]:
        """Return (is_runnable_here, reason). Real check — import + binary/weights/lang."""
        raise NotImplementedError

    def model_revision(self) -> str:
        return "unknown"

    def _run_impl(self, image_path: str) -> EngineResult:
        raise NotImplementedError

    def run(self, image_path: str) -> EngineResult:
        ok, reason = self.availability()
        if not ok:
            return EngineResult(engine=self.name, available=False, unavailable_reason=reason)
        import time
        t0 = time.perf_counter()
        try:
            res = self._run_impl(image_path)
        except Exception as exc:  # noqa: BLE001 — never crash the harness
            return EngineResult(engine=self.name, available=True, error=f"{type(exc).__name__}: {exc}",
                                latency_ms=int((time.perf_counter() - t0) * 1000))
        res.latency_ms = res.latency_ms or int((time.perf_counter() - t0) * 1000)
        res.engine = self.name
        res.available = True
        return res
