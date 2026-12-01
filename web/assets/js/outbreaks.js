/* Ongoing outbreaks: data/outbreaks.json, built by the news pipeline. Text from data is inserted as text only. */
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
  function day(iso) {
    const d = new Date(iso);
    return isNaN(d) ? "" : d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  }
  function link(ref) {
    return el("a", { class: "ob-link", href: safeHref(ref.url), rel: "noopener noreferrer", target: "_blank", text: ref.title });
  }

  function row(o) {
    const deaths = o.deaths
      ? el("div", { class: "ob-deaths" },
          el("span", { class: "ob-num", text: o.deaths.toLocaleString("en-US") }),
          el("span", { class: "ob-unit", text: o.deaths === 1 ? "death" : "deaths" }))
      : el("div", { class: "ob-deaths ob-none" }, el("span", { class: "ob-unit", text: "No deaths reported" }));
    const sameStory = o.deaths_ref && o.deaths_ref.url === o.latest.url;
    return el("li", { class: "ob-row" },
      el("div", { class: "ob-name" },
        el("span", { class: "ob-pathogen", text: o.pathogen }),
        el("span", { class: "ob-place", text: o.place })),
      deaths,
      el("div", { class: "ob-news" },
        o.deaths_ref ? el("p", { class: "ob-item" },
          el("span", { class: "ob-label", text: "Death report · " + day(o.deaths_ref.published_at) }), link(o.deaths_ref),
          el("span", { class: "item-src", text: o.deaths_ref.outlet })) : null,
        sameStory ? null : el("p", { class: "ob-item" },
          el("span", { class: "ob-label", text: "Latest · " + day(o.latest.published_at) }), link(o.latest),
          el("span", { class: "item-src", text: o.latest.outlet })),
        el("span", { class: "item-src", text: `${o.reports} ${o.reports === 1 ? "report" : "reports"} since ${day(o.first_seen)}` })));
  }

  function render(list, scope) {
    const box = $("ob-list");
    while (box.firstChild) box.removeChild(box.firstChild);
    const shown = list.filter((o) => scope === "all" || (scope === "us") === Boolean(o.us));
    $("ob-count").textContent = `${shown.length} ${shown.length === 1 ? "outbreak" : "outbreaks"}`;
    if (!shown.length) { box.appendChild(el("li", { class: "empty", text: "Nothing to show right now." })); return; }
    for (const o of shown) box.appendChild(row(o));
  }

  function renderTotals(totals) {
    const box = $("ob-totals");
    if (!totals.length) { box.hidden = true; return; }
    box.appendChild(el("span", { class: "ob-label", text: "US totals" }));
    for (const t of totals) {
      box.appendChild(el("p", { class: "ob-total" },
        el("b", { text: `${t.pathogen}: ${t.deaths.toLocaleString("en-US")} ${t.deaths === 1 ? "death" : "deaths"}` }),
        t.ref ? " · " : null, t.ref ? link(t.ref) : null,
        t.ref ? el("span", { class: "item-src", text: ` ${t.ref.outlet}, ${day(t.ref.published_at)}` }) : null));
    }
  }

  async function main() {
    let data = null;
    try {
      const r = await fetch("data/outbreaks.json", { cache: "no-cache" });
      data = r.ok ? await r.json() : null;
    } catch (e) { data = null; }
    const list = (data && data.outbreaks) || [];
    renderTotals((data && data.us_totals) || []);
    if (data && data.generated) $("strip-updated").textContent = "Updated " + day(data.generated);
    const buttons = document.querySelectorAll("#ob-filters button");
    buttons.forEach((b) => b.addEventListener("click", () => {
      buttons.forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      render(list, b.dataset.scope);
    }));
    render(list, "all");
  }
  document.addEventListener("DOMContentLoaded", main);
})();
