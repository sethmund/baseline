/* Endemicity · Forecasts page: forecast hub ensembles, Rt, wastewater. Text from data is inserted as text only. */
"use strict";

(function () {
  const SVG = "http://www.w3.org/2000/svg";
  const INK = "#0e0e0e", HOT = "#e2551f", BLUE = "#1e4fb8", GREY = "#8c897f", RULE = "#cfcdc4";
  const WW_NAMES = { "SARS-CoV-2": "COVID-19", "Influenza A virus": "Influenza A", "RSV": "RSV" };
  const LEVELS = ["Very Low", "Low", "Moderate", "High", "Very High"];

  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else n.setAttribute(k, v === true ? "" : String(v));
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      n.appendChild(typeof kid === "string" ? document.createTextNode(kid) : kid);
    }
    return n;
  }
  function svg(tag, attrs) {
    const n = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v));
    return n;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  const $ = (id) => document.getElementById(id);
  async function load(name) {
    try {
      const r = await fetch("data/" + name, { cache: "no-cache" });
      return r.ok ? await r.json() : null;
    } catch (e) { return null; }
  }
  function fmtDate(iso, opts) {
    if (!iso) return "";
    const d = new Date(iso.length === 10 ? iso + "T12:00:00Z" : iso);
    return isNaN(d) ? "" : d.toLocaleDateString("en-US", Object.assign({ month: "short", day: "numeric", timeZone: "UTC" }, opts || {}));
  }
  function fmtVal(v, key) {
    if (v === null || v === undefined) return "–";
    if (key === "ed") return (v * 100).toFixed(v < 0.01 ? 2 : 1) + "%";
    return Math.round(v).toLocaleString("en-US");
  }
  function niceStep(max, n) {
    const raw = max / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const f = raw / mag;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * mag;
  }
  function buttons(group, onPick) {
    const bs = group.querySelectorAll("button");
    bs.forEach((b) => b.addEventListener("click", () => {
      bs.forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      onPick(b);
    }));
  }

  // ---- forecasts ----------------------------------------------------------------
  let fc = null, fcKey = "hosp";
  const shown = {};   // hub id -> Set of model ids

  function fanChart(hub, t) {
    const W = 420, H = 220, L = 46, R = 8, T = 10, B = 24;
    const obs = t.observed.slice(-16);
    const dates = [...new Set(obs.map((o) => o[0]).concat(t.ensemble.map((f) => f.date)))].sort();
    const x = (d) => L + (dates.indexOf(d) / Math.max(dates.length - 1, 1)) * (W - L - R);
    const models = t.models.filter((m) => shown[hub.id] && shown[hub.id].has(m.id));
    const vals = obs.map((o) => o[1]).concat(t.ensemble.map((f) => f.q975 ?? f.q50))
      .concat(...models.map((m) => m.median.map((p) => p[1])));
    const top = Math.max(...vals.filter((v) => v !== null && v !== undefined), 1e-9);
    const step = niceStep(top, 4);
    const max = Math.ceil(top / step) * step;
    const y = (v) => T + (1 - v / max) * (H - T - B);
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "fc-svg", role: "img",
      "aria-label": hub.name + " forecast chart" });
    // gridlines and y labels
    for (let v = 0; v <= max + step / 2; v += step) {
      const yy = y(v);
      g.appendChild(svg("line", { x1: L, x2: W - R, y1: yy, y2: yy, stroke: RULE, "stroke-width": 1 }));
      const lab = svg("text", { x: L - 6, y: yy + 3, "text-anchor": "end", class: "ax" });
      lab.textContent = fmtVal(v, fcKey);
      g.appendChild(lab);
    }
    const band = (lo, hi, fill) => {
      const pts = t.ensemble.filter((f) => f[lo] !== undefined && f[hi] !== undefined);
      if (pts.length < 1) return;
      const up = pts.map((f) => `${x(f.date).toFixed(1)},${y(f[hi]).toFixed(1)}`);
      const dn = pts.slice().reverse().map((f) => `${x(f.date).toFixed(1)},${y(f[lo]).toFixed(1)}`);
      g.appendChild(svg("polygon", { points: up.concat(dn).join(" "), fill }));
    };
    band("q025", "q975", "rgba(226,85,31,0.14)");
    band("q25", "q75", "rgba(226,85,31,0.32)");
    for (const m of models) {
      const d = m.median.map((p, i) => (i ? "L" : "M") + x(p[0]).toFixed(1) + "," + y(p[1]).toFixed(1)).join(" ");
      g.appendChild(svg("path", { d, fill: "none", stroke: GREY, "stroke-width": 1, opacity: 0.8 }));
    }
    if (obs.length) {
      g.appendChild(svg("path", { d: obs.map((o, i) => (i ? "L" : "M") + x(o[0]).toFixed(1) + "," + y(o[1]).toFixed(1)).join(" "),
        fill: "none", stroke: INK, "stroke-width": 1.6 }));
      obs.forEach((o) => g.appendChild(svg("circle", { cx: x(o[0]), cy: y(o[1]), r: 2.2, fill: INK })));
    }
    const med = t.ensemble.filter((f) => f.q50 !== undefined);
    if (med.length) {
      const start = obs.length ? [[obs[obs.length - 1][0], obs[obs.length - 1][1]]] : [];
      const pts = start.concat(med.map((f) => [f.date, f.q50]));
      g.appendChild(svg("path", { d: pts.map((p, i) => (i ? "L" : "M") + x(p[0]).toFixed(1) + "," + y(p[1]).toFixed(1)).join(" "),
        fill: "none", stroke: HOT, "stroke-width": 2, "stroke-dasharray": "4 3" }));
      med.forEach((f) => g.appendChild(svg("circle", { cx: x(f.date), cy: y(f.q50), r: 2.6, fill: HOT })));
    }
    // x labels: first, the last reported week, last
    const ticks = [dates[0], obs.length ? obs[obs.length - 1][0] : null, dates[dates.length - 1]].filter(Boolean);
    [...new Set(ticks)].forEach((d, i, arr) => {
      const lab = svg("text", { x: x(d), y: H - 6, "text-anchor": i === 0 ? "start" : i === arr.length - 1 ? "end" : "middle", class: "ax" });
      lab.textContent = fmtDate(d);
      g.appendChild(lab);
    });
    return g;
  }

  function renderForecasts() {
    const grid = $("fc-grid");
    clear(grid);
    if (!fc) { grid.appendChild(el("p", { class: "empty", text: "No forecast data yet." })); return; }
    for (const hub of fc.hubs) {
      const t = hub.targets[fcKey];
      if (!t) continue;
      if (!shown[hub.id]) shown[hub.id] = new Set();
      const next = t.ensemble.find((f) => f.q50 !== undefined && (!t.observed.length || f.date > t.observed[t.observed.length - 1][0])) || t.ensemble[0];
      const card = el("article", { class: "fc-card" });
      const chartBox = el("div", { class: "fc-chart" }, fanChart(hub, t));
      const redraw = () => { clear(chartBox); chartBox.appendChild(fanChart(hub, t)); };
      const list = el("div", { class: "fc-models" });
      t.models.forEach((m) => {
        const cb = el("input", { type: "checkbox", value: m.id });
        cb.checked = shown[hub.id].has(m.id);
        cb.addEventListener("change", () => { cb.checked ? shown[hub.id].add(m.id) : shown[hub.id].delete(m.id); redraw(); });
        list.appendChild(el("label", { class: "fc-model" }, cb, m.id));
      });
      const all = el("button", { type: "button", class: "linkish", text: "All" });
      const none = el("button", { type: "button", class: "linkish", text: "None" });
      all.addEventListener("click", () => { t.models.forEach((m) => shown[hub.id].add(m.id)); list.querySelectorAll("input").forEach((i) => { i.checked = true; }); redraw(); });
      none.addEventListener("click", () => { shown[hub.id].clear(); list.querySelectorAll("input").forEach((i) => { i.checked = false; }); redraw(); });
      card.appendChild(el("div", { class: "fc-top" },
        el("h3", { text: hub.name }),
        el("span", { class: "fc-ref", text: "Forecast of " + fmtDate(hub.reference_date, { year: "numeric" }) })));
      if (next) {
        card.appendChild(el("p", { class: "fc-next" },
          el("b", { text: fmtVal(next.q50, fcKey) }),
          " week ending " + fmtDate(next.date) + " (95%: " + fmtVal(next.q025, fcKey) + "–" + fmtVal(next.q975, fcKey) + ")"));
      }
      card.appendChild(chartBox);
      card.appendChild(el("details", { class: "fc-details" },
        el("summary", { text: t.models.length + " individual models" }),
        el("div", { class: "fc-models-actions" }, "Show: ", all, " · ", none),
        list));
      grid.appendChild(card);
    }
  }

  // ---- Rt ----------------------------------------------------------------------------
  let rt = null;
  const RT_MIN = 0.6, RT_MAX = 1.4;
  const rtPos = (v) => Math.max(0, Math.min(100, ((v - RT_MIN) / (RT_MAX - RT_MIN)) * 100));

  function rtHead() {
    return el("div", { class: "rt-head", "aria-hidden": "true" },
      el("span", { class: "rt-name" }),
      el("span", { class: "rt-axis" }, ...["0.6", "0.8", "1.0", "1.2", "1.4"].map((t) => el("span", { class: t === "1.0" ? "one" : null, text: t }))),
      el("span", { class: "rt-val", text: "Rt" }));
  }

  function renderRt(disease) {
    const box = $("rt-rows");
    clear(box);
    const rows = rt.estimates.filter((e) => e.disease === disease);
    rows.sort((a, b) => (a.area === "US" ? -1 : b.area === "US" ? 1 : b.median - a.median));
    const half = Math.ceil(rows.length / 2);
    const cols = [el("div", { class: "rt-col" }, rtHead()), el("div", { class: "rt-col" }, rtHead())];
    cols.forEach((c) => box.appendChild(c));
    rows.forEach((e, i) => {
      const color = e.p_growing >= 0.75 ? HOT : e.p_growing <= 0.25 ? BLUE : GREY;
      const bar = el("span", { class: "rt-bar", "aria-hidden": "true" });
      const ci = el("span", { class: "rt-ci" });
      ci.style.left = rtPos(e.lower) + "%";
      ci.style.width = Math.max(rtPos(e.upper) - rtPos(e.lower), 0.5) + "%";
      ci.style.background = color;
      const pt = el("span", { class: "rt-pt" });
      pt.style.left = rtPos(e.median) + "%";
      pt.style.background = color;
      bar.append(el("span", { class: "rt-one" }), ci, pt);
      cols[i < half ? 0 : 1].appendChild(el("div", { class: "rt-row" + (e.area === "US" ? " rt-us" : "") },
        el("span", { class: "rt-name", text: e.name }),
        bar,
        el("span", { class: "rt-val", text: e.median.toFixed(2) }),
        el("span", { class: "visually-hidden", text: " (95% interval " + e.lower.toFixed(2) + " to " + e.upper.toFixed(2) + ", " + e.category + ")" })));
    });
  }

  function setupRt() {
    const group = $("rt-disease");
    clear(group);
    if (!rt || !rt.estimates.length) { $("rt-rows").appendChild(el("p", { class: "empty", text: "No Rt estimates yet." })); return; }
    $("rt-meta").textContent = "CDC CFA estimates from ED visits, as of " + fmtDate(rt.origin_date, { year: "numeric" }) +
      ". Bars are 95% intervals; orange when infections are probably growing, blue when probably declining.";
    rt.diseases.forEach((d, i) => group.appendChild(el("button", { type: "button", "aria-pressed": String(i === 0), "data-d": d, text: d })));
    buttons(group, (b) => renderRt(b.dataset.d));
    renderRt(rt.diseases[0]);
  }

  // ---- wastewater -------------------------------------------------------------------
  let ww = null, wwSort = { key: "name", dir: 1 };

  function nationalChart(p, weeks, cuts) {
    const W = 260, H = 90, T = 6, B = 16;
    const vals = p.national.filter((v) => v !== null);
    const max = Math.max(cuts[1], ...vals) * 1.2;
    const x = (i) => (i / Math.max(weeks.length - 1, 1)) * W;
    const y = (v) => T + (1 - v / max) * (H - T - B);
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "ww-svg", "aria-hidden": "true", focusable: "false" });
    cuts.filter((c) => c < max).forEach((c, i) => {
      g.appendChild(svg("line", { x1: 0, x2: W, y1: y(c), y2: y(c), stroke: RULE, "stroke-dasharray": "2 3" }));
      const t = svg("text", { x: W, y: y(c) + 9, class: "ax", "text-anchor": "end" });
      t.textContent = LEVELS[i];
      g.appendChild(t);
    });
    let d = "";
    p.national.forEach((v, i) => { if (v !== null) d += (d ? " L" : "M") + x(i).toFixed(1) + "," + y(v).toFixed(1); });
    g.appendChild(svg("path", { d, fill: "none", stroke: INK, "stroke-width": 2 }));
    const a = svg("text", { x: 0, y: H - 3, class: "ax" }); a.textContent = fmtDate(weeks[0]);
    const z = svg("text", { x: W, y: H - 3, class: "ax", "text-anchor": "end" }); z.textContent = fmtDate(weeks[weeks.length - 1]);
    g.append(a, z);
    return g;
  }

  function levelClass(level) { return "lv lv" + Math.max(0, LEVELS.indexOf(level)); }
  function arrow(change) {
    if (change === null || change === undefined) return "";
    if (change >= 0.25) return " ↑";
    if (change <= -0.25) return " ↓";
    return " →";
  }

  function renderWwTable() {
    const table = $("ww-table");
    const head = table.querySelector("thead tr");
    const body = table.querySelector("tbody");
    while (head.children.length > 1) head.removeChild(head.lastChild);
    for (const p of ww.pathogens) {
      const b = el("button", { type: "button", "data-sort": p.id, text: WW_NAMES[p.id] || p.id });
      head.appendChild(el("th", { scope: "col" }, b));
    }
    head.querySelectorAll("button").forEach((b) => {
      b.onclick = () => {
        wwSort = { key: b.dataset.sort, dir: wwSort.key === b.dataset.sort ? -wwSort.dir : (b.dataset.sort === "name" ? 1 : -1) };
        renderWwTable();
      };
    });
    const byArea = {};
    for (const p of ww.pathogens) for (const s of p.states) {
      byArea[s.area] = byArea[s.area] || { name: s.name };
      byArea[s.area][p.id] = s;
    }
    const rows = Object.values(byArea);
    rows.sort((a, b) => {
      if (wwSort.key === "name") return wwSort.dir * a.name.localeCompare(b.name);
      const va = a[wwSort.key] ? a[wwSort.key].wval : -1, vb = b[wwSort.key] ? b[wwSort.key].wval : -1;
      return wwSort.dir * (va - vb);
    });
    clear(body);
    for (const r of rows) {
      const tr = el("tr", {}, el("th", { scope: "row", text: r.name }));
      for (const p of ww.pathogens) {
        const s = r[p.id];
        tr.appendChild(s
          ? el("td", { class: levelClass(s.level), title: s.sites + " sites · 3-week change " + (s.change_3wk === null ? "n/a" : Math.round(s.change_3wk * 100) + "%") },
              s.level + arrow(s.change_3wk))
          : el("td", { class: "lv-none", text: "–" }));
      }
      body.appendChild(tr);
    }
  }

  function setupWastewater() {
    const nat = $("ww-national");
    clear(nat);
    if (!ww || !ww.pathogens) { nat.appendChild(el("p", { class: "empty", text: "No wastewater data yet." })); return; }
    $("ww-meta").textContent = "CDC NWSS, week ending " + fmtDate(ww.latest_week, { year: "numeric" }) +
      ". Median across sites. Arrows compare with three weeks earlier (±25%).";
    for (const p of ww.pathogens) {
      nat.appendChild(el("div", { class: "ww-card" },
        el("div", { class: "ww-top" },
          el("span", { class: "ww-name", text: WW_NAMES[p.id] || p.id }),
          el("span", { class: levelClass(p.national_level) + " ww-level", text: p.national_level || "–" })),
        nationalChart(p, ww.weeks, ww.cuts[p.id])));
    }
    renderWwTable();
  }

  async function main() {
    [fc, rt, ww] = await Promise.all(["forecasts.json", "rt.json", "wastewater.json"].map(load));
    const stamps = [fc, rt, ww].filter(Boolean).map((o) => o.generated).sort();
    $("strip-updated").textContent = stamps.length ? "Updated " + fmtDate(stamps[stamps.length - 1], { year: "numeric" }) : "";
    buttons($("fc-target"), (b) => { fcKey = b.dataset.target; renderForecasts(); });
    renderForecasts();
    setupRt();
    setupWastewater();
  }
  document.addEventListener("DOMContentLoaded", main);
})();
