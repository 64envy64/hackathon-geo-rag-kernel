/* Kernel zero-build evidence viewer (vanilla JS, no framework/build step).
   Flow: ask -> /query -> render answer + grounding badge + citation chips ->
   click a chip -> load the rendered page image and overlay the bbox region(s).
   bbox coords are in rendered-image pixel space, so the overlay scales by displayed/natural width. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; };

  let citations = [];   // flattened {doc_id, page_number, bbox, bboxes, quote, label}
  let activeIdx = -1;

  document.addEventListener("DOMContentLoaded", () => {
    showEnv();
    $("ask").addEventListener("click", ask);
    $("q").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask(); });
    document.addEventListener("keydown", (e) => {
      if (e.target && e.target.tagName === "TEXTAREA") return;
      if (e.key === "j") cycle(1);
      if (e.key === "k") cycle(-1);
    });
  });

  async function showEnv() {
    try {
      const d = await fetch("/health/dependencies").then((r) => r.json());
      const remote = d.inference_mode === "remote";
      const b = $("env");
      b.textContent = remote ? "🔴 REMOTE · данные покидают периметр" : "🟢 LOCAL · zero-egress";
      b.className = "badge " + (remote ? "remote" : "local");
    } catch (_) { /* offline */ }
  }

  async function ask() {
    const question = $("q").value.trim();
    const btn = $("ask");
    if (!question || btn.disabled) return;   // guard concurrent in-flight requests
    btn.disabled = true;
    $("status").textContent = "…";
    $("answer").innerHTML = "";
    try {
      const data = await fetch("/query", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, mode: $("mode").value, top_k: 8, include_trace: true }),
      }).then((r) => r.json());
      $("status").textContent = "";
      renderAnswer(data);
    } catch (e) {
      $("status").textContent = "ошибка: " + e;
    } finally {
      btn.disabled = false;
    }
  }

  function gradeBadge(status) {
    const map = { grounded: ["grounded", "Grounded"], partially_grounded: ["partial", "Partially grounded"],
                  insufficient_evidence: ["insufficient", "Недостаточно данных"] };
    const [cls, label] = map[status] || ["partial", status || "?"];
    return Object.assign(el("span", "badge " + cls, label), {});
  }

  function renderAnswer(data) {
    const wrap = el("div", "answer");
    const badges = el("div", "badges");
    badges.appendChild(gradeBadge(data.grounding_status));
    if (typeof data.grounding_score === "number")
      badges.appendChild(el("span", "badge", "score " + data.grounding_score.toFixed(2)));
    if (data.egress && data.egress !== "none")
      badges.appendChild(el("span", "badge", "egress: " + data.egress));
    wrap.appendChild(badges);

    wrap.appendChild(el("div", null, data.answer || "—"));

    // citation + fact chips (both carry a local page+bbox)
    citations = [];
    (data.citations || []).forEach((c) => {
      if (!c.bbox && !(c.bboxes && c.bboxes.length)) return;
      citations.push({ doc_id: c.doc_id, page_number: c.page_number, bbox: c.bbox,
                       bboxes: c.bboxes || [], quote: c.quote || "",
                       label: `${shortDoc(c.doc_id)} · стр.${c.page_number}` });
    });
    const trace = data.trace || {};
    (trace.facts || []).forEach((f) => {
      if (!f.bbox) return;
      citations.push({ doc_id: f.doc_id, page_number: f.page_number, bbox: f.bbox, bboxes: [f.bbox],
                       quote: f.source_text || "", fact: true,
                       label: `ФАКТ ${f.parameter}=${f.raw_value || f.value}${f.unit || ""} · стр.${f.page_number}` });
    });

    if (citations.length) {
      wrap.appendChild(el("div", "muted", "Доказательства (клик → подсветка области):"));
      const chips = el("div", "chips");
      citations.forEach((c, i) => {
        const chip = el("div", "chip" + (c.fact ? " fact" : ""), c.label);
        chip.title = c.quote;
        chip.addEventListener("click", () => openCitation(i));
        chips.appendChild(chip);
      });
      wrap.appendChild(chips);
    } else {
      wrap.appendChild(el("div", "muted", "Локальных цитат нет (загрузите документ и переспросите)."));
    }

    // "Why this answer?" trace
    const det = el("details");
    det.appendChild(el("summary", null, "Почему этот ответ? (retrieval trace)"));
    det.appendChild(el("pre", null, JSON.stringify({
      route: trace.route, retrieved: trace.retrieved, reranked: trace.reranked,
      reranker_model_id: trace.reranker_model_id || "(none)", facts: (trace.facts || []).length,
      inference_mode: data.inference_mode, route_receipt_id: data.route_receipt_id,
    }, null, 2)));
    wrap.appendChild(det);

    $("answer").innerHTML = "";
    $("answer").appendChild(wrap);
    if (citations.length) openCitation(0);
  }

  function cycle(delta) {
    if (!citations.length) return;
    openCitation((activeIdx + delta + citations.length) % citations.length);
  }

  function openCitation(i) {
    activeIdx = i;
    const c = citations[i];
    document.querySelectorAll(".chip").forEach((ch, idx) => ch.classList.toggle("active", idx === i));
    const viewer = $("viewer");
    viewer.innerHTML = "";
    const stage = el("div"); stage.id = "stage";
    const img = el("img");
    img.alt = c.label;
    img.addEventListener("load", () => drawHighlights(stage, img, c));
    img.addEventListener("error", () => { viewer.innerHTML = ""; viewer.appendChild(el("div", "empty", "Страница ещё не отрендерена (RENDER_MAX_PAGES?).")); });
    img.src = `/documents/${encodeURIComponent(c.doc_id)}/pages/${c.page_number}/image`;
    stage.appendChild(img);
    viewer.appendChild(stage);
  }

  function drawHighlights(stage, img, c) {
    stage.querySelectorAll(".hl").forEach((n) => n.remove());
    const scale = img.clientWidth / (img.naturalWidth || img.clientWidth || 1);
    const boxes = c.bboxes && c.bboxes.length ? c.bboxes : (c.bbox ? [c.bbox] : []);
    const primaryKey = c.bbox ? boxKey(c.bbox) : null;
    boxes.forEach((b) => {
      if (!b) return;
      // pixel-space by default; defensively rescale a normalized (0-1000) bbox if one ever leaks
      const norm = b.coord_space === "norm_1000";
      const sx = norm ? img.clientWidth / 1000 : scale;
      const sy = norm ? img.clientHeight / 1000 : scale;
      const d = el("div", "hl" + (primaryKey && boxKey(b) === primaryKey ? " primary" : ""));
      d.style.left = (b.x0 * sx) + "px";
      d.style.top = (b.y0 * sy) + "px";
      d.style.width = Math.max(2, (b.x1 - b.x0) * sx) + "px";
      d.style.height = Math.max(2, (b.y1 - b.y0) * sy) + "px";
      stage.appendChild(d);
    });
    const primary = stage.querySelector(".hl.primary") || stage.querySelector(".hl");
    if (primary) primary.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  const boxKey = (b) => `${b.x0},${b.y0},${b.x1},${b.y1}`;
  const shortDoc = (id) => (id || "").replace(/^doc_/, "").slice(0, 8);
})();
