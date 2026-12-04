/* Selected papers archive: every paper from data/papers.json, newest publication first, grouped by publication month. */
(function () {
  "use strict";
  function el(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "text") node.textContent = v;
      else node.setAttribute(k, v === true ? "" : String(v));
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      node.appendChild(typeof kid === "string" ? document.createTextNode(kid) : kid);
    }
    return node;
  }
  function $(id) { return document.getElementById(id); }
  function safeHref(url) {
    try {
      const u = new URL(url, window.location.href);
      return u.protocol === "https:" || u.protocol === "http:" ? u.href : "#";
    } catch (e) { return "#"; }
  }
  function month(iso, opts) {
    const d = new Date((iso || "").slice(0, 7) + "-15T12:00:00Z");
    return isNaN(d) ? "" : d.toLocaleDateString("en-US", Object.assign({ month: "long", year: "numeric", timeZone: "UTC" }, opts));
  }
  function day(iso) {
    const d = new Date(iso + "T12:00:00Z");
    return isNaN(d) ? "" : d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  }

  function row(p) {
    const meta = p.journal || "";
    return el("li", { class: "paper-row" },
      el("span", { class: "paper-row-date", text: day(p.published || p.added) || month(p.published || p.added, { month: "short" }) }),
      el("div", { class: "paper-row-body" },
        el("span", { class: "paper-journal" }, p.preprint ? el("span", { class: "tag tag-pre", text: "Preprint" }) : null, meta),
        el("a", { class: "paper-title", href: safeHref(p.url), rel: "noopener noreferrer", target: "_blank", text: p.title }),
        p.why ? el("p", { class: "paper-why", text: p.why }) : null,
        el("span", { class: "item-src", text: [p.authors, p.pathogen, p.place, p.study_type].filter(Boolean).join(" · ") })));
  }

  function render(papers, query) {
    const box = $("papers-archive");
    while (box.firstChild) box.removeChild(box.firstChild);
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = papers.filter((p) => {
      const hay = [p.title, p.journal, p.why, p.pathogen, p.place, p.study_type, p.authors, p.preprint ? "preprint" : ""]
        .join(" ").toLowerCase();
      return words.every((w) => hay.includes(w));
    });
    $("papers-count").textContent = words.length ? `${shown.length} of ${papers.length}` : `${papers.length} papers`;
    if (!shown.length) {
      box.appendChild(el("p", { class: "empty", text: papers.length ? "Nothing matches that filter." : "No papers selected yet." }));
      return;
    }
    let current = null, list = null;
    for (const p of shown) {
      const m = month(p.published || p.added) || "Undated";
      if (m !== current) {
        current = m;
        box.appendChild(el("h3", { class: "papers-month", text: m }));
        list = box.appendChild(el("ul", { class: "papers-list" }));
      }
      list.appendChild(row(p));
    }
  }

  async function main() {
    let data = null;
    try {
      const r = await fetch("data/papers.json", { cache: "no-cache" });
      data = r.ok ? await r.json() : null;
    } catch (e) { data = null; }
    const papers = (data && data.papers) || [];
    const input = $("papers-filter");
    const fromUrl = new URLSearchParams(window.location.search).get("q") || "";
    input.value = fromUrl;
    render(papers, fromUrl);
    input.addEventListener("input", () => render(papers, input.value));
    const lastAdded = papers.map((p) => p.added || "").sort().pop();
    if (lastAdded) $("strip-updated").textContent = "Last added " + day(lastAdded);
  }
  document.addEventListener("DOMContentLoaded", main);
})();
