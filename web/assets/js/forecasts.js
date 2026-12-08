/* Endemicity · Advanced pages, one per disease (body data-adv): forecast hub ensembles, state flu forecast, Rt,
   wastewater, H5, vaccination coverage. Text from data is inserted as text only. */
"use strict";

(function () {
  const SVG = "http://www.w3.org/2000/svg";
  // Colors come from the stylesheet so charts follow light/dark mode.
  const cssVar = (name, fallback) => (getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback);
  const INK = cssVar("--ink", "#12201c"), HOT = cssVar("--above-fill", "#b42a45"), BLUE = cssVar("--below", "#3a6a96"),
    GREY = cssVar("--grey", "#7e868c"), RULE = cssVar("--rule", "#d0dad6"), COUNT = cssVar("--count", "#8a6d0b");
  // Forecasts are counts, so they take the count color; its bands are the same color, see-through.
  const tint = (hex, a) => "rgba(" + [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(",") + "," + a + ")";
  // lighter than every scale's lowest color in light mode, darker than all of them in dark mode
  const NO_DATA = matchMedia("(prefers-color-scheme: dark)").matches ? "#1e2a27" : "#f6f9f8";
  const WW_NAMES = { "SARS-CoV-2": "COVID-19", "Influenza A virus": "Influenza A", "RSV": "RSV" };
  const LEVELS = ["Very Low", "Low", "Moderate", "High", "Very High"];
  // which disease this page is for; the hub, Rt and wastewater names for it
  const ADV = document.body.dataset.adv || "";
  const ADV_KEYS = {
    covid: { hub: "covid", rt: "COVID-19", ww: "SARS-CoV-2" },
    flu: { hub: "flu", rt: "Influenza", ww: "Influenza A virus" },
    rsv: { hub: "rsv", rt: "RSV", ww: "RSV" },
  }[ADV] || null;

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
      const r = await fetch("/data/" + name, { cache: "no-cache" });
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

  // Press the button in a filter group whose data attribute matches, as a click would.
  function press(group, attr, value) {
    group.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset[attr] === value)));
  }

  // ---- shareable links ----------------------------------------------------------------
  // Each section keeps the query for its current view: ?fc=TX#forecasts, ?flu=TX#flu, ?rt=COVID-19&state=TX#rt,
  // ?wastewater=RSV&state=TX#wastewater. Picking a state or a
  // virus updates the address bar to that section's view, and each section's Share button shares its own.
  const views = { forecasts: {}, flu: {}, rt: {}, wastewater: {}, h5: {}, wildbirds: {}, vaccines: {} };
  // Links use postal codes (TX). The flu file keys states by FIPS, so names are mapped through the Rt and
  // wastewater files, which use postal codes.
  const POSTAL = {};
  function learnPostal() {
    for (const e of (rt && rt.estimates) || []) POSTAL[e.name] = e.area;
    for (const p of (ww && ww.pathogens) || []) for (const x of p.states) POSTAL[x.name] = x.area;
    for (const x of (h5 && h5.states) || []) POSTAL[x.name] = x.area;
  }
  let ready = false;   // the first draw on page load doesn't touch the address bar
  function viewUrl(section) {
    const u = new URL(window.location.href);
    u.search = "";
    for (const [k, v] of Object.entries(views[section])) if (v) u.searchParams.set(k, v);
    u.hash = section;
    return u;
  }
  // what the Share button hands out: the section's own short page, which carries a preview of that section and
  // forwards to it (/advanced/flu/vaccines/?vx=TX)
  function shareUrl(section) {
    const u = viewUrl(section);
    if (!ADV) return u;
    u.pathname = "/advanced/" + ADV + "/" + section + "/";
    u.hash = "";
    return u;
  }
  function setView(section, params) {
    views[section] = params;
    if (ready) history.replaceState(null, "", viewUrl(section));
  }
  async function share(btn) {
    const url = btn.dataset.shareUrl ? new URL(btn.dataset.shareUrl, window.location.origin).toString()
      : shareUrl(btn.dataset.share).toString();
    const title = btn.dataset.shareTitle || document.querySelector("#" + btn.dataset.share + " h2").textContent + " · Endemicity";
    try {
      if (navigator.share) { await navigator.share({ title, url }); return; }
      await navigator.clipboard.writeText(url);
      btn.textContent = "Link copied";
    } catch (e) {
      if (e && e.name === "AbortError") return;
      window.prompt("Copy this link:", url);
    }
    setTimeout(() => { btn.textContent = "Share"; }, 2000);
  }

  // ---- forecasts ----------------------------------------------------------------
  let fc = null, fcKey = "hosp", fcArea = "US", fcStates = null;
  const shown = {};   // hub id -> Set of model ids

  function fanChart(hub, t, key) {
    key = key || fcKey;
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
      lab.textContent = fmtVal(v, key);
      g.appendChild(lab);
    }
    const band = (lo, hi, fill) => {
      const pts = t.ensemble.filter((f) => f[lo] !== undefined && f[hi] !== undefined);
      if (pts.length < 1) return;
      const up = pts.map((f) => `${x(f.date).toFixed(1)},${y(f[hi]).toFixed(1)}`);
      const dn = pts.slice().reverse().map((f) => `${x(f.date).toFixed(1)},${y(f[lo]).toFixed(1)}`);
      g.appendChild(svg("polygon", { points: up.concat(dn).join(" "), fill }));
    };
    band("q025", "q975", tint(COUNT, 0.14));
    band("q25", "q75", tint(COUNT, 0.32));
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
        fill: "none", stroke: COUNT, "stroke-width": 2, "stroke-dasharray": "4 3" }));
      med.forEach((f) => g.appendChild(svg("circle", { cx: x(f.date), cy: y(f.q50), r: 2.6, fill: COUNT })));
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
    const stateName = fcArea === "US" ? "" : (Object.keys(POSTAL).find((n) => POSTAL[n] === fcArea) || fcArea);
    for (const hub of fc.hubs.filter((h) => !ADV_KEYS || h.id === ADV_KEYS.hub)) {
      let t = hub.targets[fcKey];
      if (!t) continue;
      if (fcArea !== "US") {
        // a state: the hub ensemble and that state's reported weeks; individual models are national only
        const st = fcStates && fcStates.hubs[hub.id] && fcStates.hubs[hub.id][fcKey] && fcStates.hubs[hub.id][fcKey][fcArea];
        if (!st || !st.ensemble.length) {
          grid.appendChild(el("article", { class: "fc-card" },
            el("div", { class: "fc-top" }, el("h3", { text: hub.name + " · " + stateName })),
            el("p", { class: "empty", text: "No state forecast this week." })));
          continue;
        }
        t = { observed: st.observed, ensemble: st.ensemble, models: [] };
      }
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
        el("h3", { text: hub.name + (stateName ? " · " + stateName : "") }),
        el("span", { class: "fc-ref", text: "Forecast of " + fmtDate(hub.reference_date, { year: "numeric" }) })));
      if (next) {
        card.appendChild(el("p", { class: "fc-next" },
          el("b", { text: fmtVal(next.q50, fcKey) }),
          " week ending " + fmtDate(next.date) + " (95%: " + fmtVal(next.q025, fcKey) + "–" + fmtVal(next.q975, fcKey) + ")"));
      }
      card.appendChild(chartBox);
      if (t.models.length) card.appendChild(el("details", { class: "fc-details" },
        el("summary", { text: t.models.length + " individual models" }),
        el("div", { class: "fc-models-actions" }, "Show: ", all, " · ", none),
        list));
      grid.appendChild(card);
    }
  }

  async function selectFc(code) {
    if (code !== "US" && !fcStates) fcStates = await load("forecasts_states.json");
    fcArea = code;
    $("fc-pick").value = code;
    setView("forecasts", { fc: code === "US" ? "" : code });
    const modelKey = document.querySelector(".fc-legend .sw-model");
    if (modelKey) modelKey.parentNode.hidden = code !== "US";   // individual models are national only
    renderForecasts();
  }
  function setupFcPick() {
    const pick = $("fc-pick");
    Object.keys(POSTAL).filter((n) => POSTAL[n] !== "US").sort().forEach((n) => pick.appendChild(el("option", { value: POSTAL[n], text: n })));
    pick.addEventListener("change", () => selectFc(pick.value));
  }

  // ---- shared state map ----------------------------------------------------------------
  // geometry: assets/geo/states.json, state name -> SVG path (Albers USA with AK, HI and PR insets)
  let PATHS = null;
  function drawMap(svgEl, fillFor, titleFor, onPick) {
    clear(svgEl);
    for (const [name, d] of Object.entries(PATHS || {})) {
      const path = svg("path", { d, class: "st", fill: fillFor(name) || NO_DATA, tabindex: onPick ? 0 : -1, "data-n": name });
      const t = svg("title", {});
      t.textContent = titleFor(name);
      path.appendChild(t);
      svgEl.appendChild(path);
    }
    svgEl._onPick = onPick;   // the latest callback wins; listeners are attached once
    if (onPick && !svgEl.dataset.wired) {
      svgEl.dataset.wired = "1";
      const pick = (e) => { const p = e.target.closest(".st"); if (p && p.dataset.n && svgEl._onPick) svgEl._onPick(p.dataset.n); };
      svgEl.addEventListener("click", pick);
      svgEl.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(e); } });
    }
  }
  function legend(box, items) {
    clear(box);
    for (const [label, color] of items) {
      const sw = el("span", { class: "sw sw-box" });
      sw.style.background = color;
      box.appendChild(el("li", {}, sw, label));
    }
  }
  // Maps: steel for falling, rose for rising, gray-green for no change; graded levels run pale to deep rose.
  const TREND = [["Declining", "#3a6a96"], ["Likely declining", "#a9c2da"], ["Not changing", "#dde6e2"],
    ["Likely growing", "#eba9b8"], ["Growing", "#b42a45"]];
  const TREND_COLOR = Object.fromEntries(TREND.map(([k, c]) => [k.toLowerCase(), c]));   // CFA capitalizes these differently

  // ---- state flu forecast ------------------------------------------------------------
  // Two sources: the CDC FluSight ensemble (default) and my model (optional).
  let flu = null, fluMeasure = "rate", fluWeek = 1, fluSel = "US", fluSrc = "ens";
  const RATE = [[0.5, "#f6dde3"], [1, "#eba9b8"], [2, "#d9677f"], [3, "#b42a45"], [5, "#8a1f37"], [Infinity, "#551224"]];
  const RATE_L = ["under 0.5", "0.5–1", "1–2", "2–3", "3–5", "5 or more"];
  const CHG = [[-30, "#3a6a96"], [-10, "#a9c2da"], [10, "#dde6e2"], [30, "#eba9b8"], [Infinity, "#b42a45"]];
  const CHG_L = ["down 30% or more", "down 10–30%", "within 10%", "up 10–30%", "up 30% or more"];
  const ENS_TREND = [["Large decrease", "#3a6a96"], ["Decrease", "#a9c2da"], ["Stable", "#dde6e2"],
    ["Increase", "#eba9b8"], ["Large increase", "#b42a45"]];
  const ENS_COLOR = Object.fromEntries(ENS_TREND.map(([k, c]) => [k.toLowerCase(), c]));
  const binColor = (v, scale) => scale.find(([t]) => v < t)[1];
  const fmtN = (v, d) => v === null || v === undefined ? "–" :
    Number(v).toLocaleString("en-US", { maximumFractionDigits: d || 0, minimumFractionDigits: d || 0 });
  const isEns = () => fluSrc === "ens";
  const at = (arr, i) => (arr && arr[i] !== undefined ? arr[i] : null);

  // the selected source's numbers for one state, in one shape
  function src(st) {
    if (!st) return null;
    return isEns()
      ? { fc: st.ens_fc || [], rate: st.ens_rate || [], chg2: st.ens_chg2, trend: st.ens_trend }
      : { fc: st.fc || [], rate: st.fc_rate || [], chg2: st.chg2, trend: st.trend };
  }
  function fluByName() {
    const out = {};
    for (const [code, st] of Object.entries(flu.states)) out[st.name] = code;
    return out;
  }
  function fluFill(st) {
    const s = src(st);
    if (!s) return null;
    if (fluMeasure === "rate") { const r = at(s.rate, fluWeek); return r === null ? null : binColor(r, RATE); }
    if (fluMeasure === "chg") return s.chg2 === null || s.chg2 === undefined ? null : binColor(s.chg2, CHG);
    if (!s.trend) return null;
    return (isEns() ? ENS_COLOR : TREND_COLOR)[s.trend.toLowerCase()];
  }
  function fluTitle(st) {
    const s = src(st);
    if (!s) return "";
    if (fluMeasure === "rate") {
      const q = at(s.fc, fluWeek);
      return st.name + ": " + fmtN(at(s.rate, fluWeek), 2) + " admissions per 100k (median " + fmtN(q && q[2]) + ")";
    }
    if (fluMeasure === "chg") return st.name + ": " + (s.chg2 === null || s.chg2 === undefined ? "–" : (s.chg2 > 0 ? "+" : "") + fmtN(s.chg2) + "%") + " in 2 weeks";
    if (!s.trend) return st.name + ": –";
    return isEns() ? st.name + ": most likely " + s.trend.toLowerCase()
      : st.name + ": " + s.trend.toLowerCase() + ", Rt " + fmtN(st.rt[1], 2);
  }
  function paintFlu() {
    const byName = fluByName();
    const us = flu.states.US;
    drawMap($("flu-map"), (n) => fluFill(flu.states[byName[n]]), (n) => fluTitle(flu.states[byName[n]]),
      (n) => byName[n] && selectFlu(byName[n]));
    for (const p of $("flu-map").querySelectorAll(".st")) p.classList.toggle("sel", byName[p.dataset.n] === fluSel);
    $("flu-weeks").hidden = fluMeasure !== "rate";
    if (fluMeasure === "rate") {
      legend($("flu-legend"), RATE_L.map((l, i) => [l, RATE[i][1]]));
      $("flu-legend").prepend(el("li", { class: "legend-title", text: "Median forecast per 100k, week ending " + fmtDate(us.fc_dates[fluWeek]) + ":" }));
    }
    else if (fluMeasure === "chg") legend($("flu-legend"), CHG_L.map((l, i) => [l, CHG[i][1]]));
    else legend($("flu-legend"), isEns() ? ENS_TREND : TREND);
  }
  // the state chart is the same chart as the Forecasts cards above, so US matches the Influenza card
  function fluTarget(st) {
    const s = src(st);
    const observed = st.dates.map((d, i) => [d, st.hosp[i]]).filter((o) => o[1] !== null);
    const ensemble = st.fc_dates.map((d, h) => {
      const q = at(s.fc, h);
      return q ? { date: d, q025: q[0], q25: q[1], q50: q[2], q75: q[3], q975: q[4] } : { date: d };
    });
    const models = [];
    if (!isEns() && st.ens_fc) {
      models.push({ id: "FluSight ensemble", median: st.fc_dates.map((d, h) => [d, at(st.ens_fc, h) && st.ens_fc[h][2]])
        .filter((p) => p[1] !== null && p[1] !== undefined) });
    }
    shown["flu-state"] = new Set(models.map((m) => m.id));
    return { observed, ensemble, models };
  }
  function chartLegend() {
    const box = $("flu-chart-legend");
    clear(box);
    const items = [["sw-obs", "Reported (NHSN)"], ["sw-med", isEns() ? "FluSight ensemble median" : "My model median"],
      ["sw-50", "50% interval"], ["sw-95", "95% interval"]];
    items.forEach(([c, t]) => box.appendChild(el("li", {}, el("span", { class: "sw " + c }), t)));
    if (!isEns()) {
      const sw = el("span", { class: "sw sw-line" });
      sw.style.background = GREY;
      box.appendChild(el("li", {}, sw, "FluSight ensemble median"));
    }
  }
  function selectFlu(code) {
    if (!flu.states[code]) code = "US";
    fluSel = code;
    setView("flu", { flu: code === "US" ? "" : POSTAL[flu.states[code].name] || flu.states[code].name, source: isEns() ? "" : "model" });
    const st = flu.states[code], s = src(st);
    $("flu-pick").value = code;
    const box = $("flu-kv");
    clear(box);
    const last = st.fc_dates.length - 1, q = at(s.fc, last) || [];
    const rows = [[fmtN(st.last), "admissions, week ending " + fmtDate(flu.data_through)],
      [fmtN(q[2]), "median forecast, week ending " + fmtDate(st.fc_dates[last])],
      [fmtN(q[0]) + "–" + fmtN(q[4]), "95% interval"]];
    if (isEns()) rows.push([s.trend || "–", "most likely 2-week change"]);
    else {
      const e = at(st.ens_fc, last);
      rows.push([fmtN(st.rt[1], 2), "Rt · " + st.trend.toLowerCase()],
        [e && e[2] !== null ? fmtN(e[2]) : "–", "FluSight ensemble median"]);
    }
    rows.forEach(([b, t]) => box.appendChild(el("div", {}, el("b", { text: b }), el("span", { text: t }))));
    $("flu-chart-title").textContent = st.name + ": weekly flu admissions";
    const c = $("flu-chart");
    clear(c);
    c.appendChild(fanChart({ id: "flu-state", name: st.name + " flu admissions" }, fluTarget(st), "hosp"));
    chartLegend();
    paintFlu();
  }
  function fluText() {
    const us = flu.states.US, s = src(us), last = us.fc_dates.length - 1;
    const codes = Object.keys(flu.states).filter((k) => k !== "US");
    const q = at(s.fc, last);
    const chg = q && us.last ? 100 * (q[2] - us.last) / us.last : null;
    const head = chg === null ? "" : "US flu admissions: " + (chg >= 0 ? "up" : "down") + " about " +
      fmtN(Math.abs(chg)) + "% by " + fmtDate(us.fc_dates[last]) + ". ";
    if (isEns()) {
      const up = codes.filter((k) => /increase/i.test(flu.states[k].ens_trend || "")).length;
      const down = codes.filter((k) => /decrease/i.test(flu.states[k].ens_trend || "")).length;
      $("flu-lede").textContent = head + "Increasing in " + up + " of " + codes.length + " states and territories, decreasing in " + down + ".";
      $("flu-meta").textContent = "CDC FluSight ensemble, " + fmtDate(flu.reference_date, { year: "numeric" }) + ".";
      return;
    }
    const growing = codes.filter((k) => /growing/i.test(flu.states[k].trend)).length;
    const declining = codes.filter((k) => /declining/i.test(flu.states[k].trend)).length;
    $("flu-lede").textContent = head + "Growing in " + growing + " of " + codes.length + " states and territories, declining in " + declining + ".";
    const bt = flu.backtest && flu.backtest.models;
    const rel = (id) => (bt || []).find((m) => m.model === id);
    const me = rel("joint"), ens = rel("FluSight-ensemble");
    $("flu-meta").textContent = "My model, data through " + fmtDate(flu.data_through, { year: "numeric" }) + "." +
      (me && ens ? " Backtest WIS " + me.rel_wis.toFixed(2) + "× FluSight baseline (ensemble " + ens.rel_wis.toFixed(2) + "×)." : "");
  }
  function setupFlu() {
    if (!flu || !flu.states || !flu.states.US) { $("flu").hidden = true; return; }
    const us = flu.states.US;
    const hasEns = Array.isArray(us.ens_fc) && us.ens_fc.some((f) => f && f[2] !== null);
    fluSrc = hasEns ? "ens" : "model";
    const srcBox = $("flu-source");
    srcBox.hidden = !hasEns;
    srcBox.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.s === fluSrc)));
    buttons(srcBox, (b) => { fluSrc = b.dataset.s; fluText(); selectFlu(fluSel); });
    const codes = Object.keys(flu.states).filter((k) => k !== "US").sort((a, b) => flu.states[a].name.localeCompare(flu.states[b].name));
    const weeks = $("flu-weeks");
    clear(weeks);
    us.fc_dates.forEach((d, i) => weeks.appendChild(el("button", { type: "button", "data-w": i, "aria-pressed": String(i === fluWeek), text: fmtDate(d) })));
    buttons(weeks, (b) => { fluWeek = +b.dataset.w; paintFlu(); });
    buttons($("flu-measure"), (b) => { fluMeasure = b.dataset.m; paintFlu(); });
    const pick = $("flu-pick");
    ["US"].concat(codes).forEach((k) => pick.appendChild(el("option", { value: k, text: flu.states[k].name })));
    pick.addEventListener("change", () => selectFlu(pick.value));
    fluText();
    selectFlu("US");
  }

  // ---- county shapes (for zooming a state) ----------------------------------------------
  const FIPS = { "Alabama": "01", "Alaska": "02", "Arizona": "04", "Arkansas": "05", "California": "06", "Colorado": "08",
    "Connecticut": "09", "Delaware": "10", "District of Columbia": "11", "Florida": "12", "Georgia": "13", "Hawaii": "15",
    "Idaho": "16", "Illinois": "17", "Indiana": "18", "Iowa": "19", "Kansas": "20", "Kentucky": "21", "Louisiana": "22",
    "Maine": "23", "Maryland": "24", "Massachusetts": "25", "Michigan": "26", "Minnesota": "27", "Mississippi": "28",
    "Missouri": "29", "Montana": "30", "Nebraska": "31", "Nevada": "32", "New Hampshire": "33", "New Jersey": "34",
    "New Mexico": "35", "New York": "36", "North Carolina": "37", "North Dakota": "38", "Ohio": "39", "Oklahoma": "40",
    "Oregon": "41", "Pennsylvania": "42", "Rhode Island": "44", "South Carolina": "45", "South Dakota": "46",
    "Tennessee": "47", "Texas": "48", "Utah": "49", "Vermont": "50", "Virginia": "51", "Washington": "53",
    "West Virginia": "54", "Wisconsin": "55", "Wyoming": "56", "Puerto Rico": "72" };
  let COUNTIES;   // undefined: not loaded yet; null: unavailable
  function decodeTopo(topo) {
    const [sx, sy] = topo.transform.scale, [tx, ty] = topo.transform.translate;
    const arcs = topo.arcs.map((a) => { let x = 0, y = 0; return a.map(([dx, dy]) => { x += dx; y += dy; return [x * sx + tx, y * sy + ty]; }); });
    const arc = (i) => (i >= 0 ? arcs[i] : arcs[~i].slice().reverse());
    const ring = (idx) => { const pts = []; idx.forEach((i, k) => { const a = arc(i); pts.push(...(k ? a.slice(1) : a)); }); return pts; };
    const out = [];
    for (const g of topo.objects.counties.geometries) {
      const polys = g.type === "Polygon" ? [g.arcs.map(ring)] : g.type === "MultiPolygon" ? g.arcs.map((p) => p.map(ring)) : null;
      if (polys) out.push({ id: String(g.id).padStart(5, "0"), name: (g.properties || {}).name || "", polys });
    }
    return out;
  }
  async function loadCounties() {
    if (COUNTIES !== undefined) return COUNTIES;
    try {
      const r = await fetch("/assets/geo/counties-10m.json");
      COUNTIES = r.ok ? decodeTopo(await r.json()) : null;
    } catch (e) { COUNTIES = null; }
    return COUNTIES;
  }
  // one state's counties, fitted to the same box as the national map
  function drawCounties(svgEl, stateFips, fillFor, titleFor) {
    clear(svgEl);
    const shapes = (COUNTIES || []).filter((c) => c.id.slice(0, 2) === stateFips);
    const lon = (p) => (stateFips === "02" && p[0] > 0 ? p[0] - 360 : p[0]);   // the Aleutians cross 180°
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    shapes.forEach((c) => c.polys.forEach((poly) => poly[0].forEach((p) => {
      x0 = Math.min(x0, lon(p)); x1 = Math.max(x1, lon(p)); y0 = Math.min(y0, p[1]); y1 = Math.max(y1, p[1]);
    })));
    const k = Math.cos(((y0 + y1) / 2) * Math.PI / 180);
    const VX = 20, VW = 920, VH = 520, PAD = 12;
    const s = Math.min((VW - 2 * PAD) / ((x1 - x0) * k), (VH - 2 * PAD) / (y1 - y0));
    const ox = VX + (VW - (x1 - x0) * k * s) / 2, oy = (VH - (y1 - y0) * s) / 2;
    const pt = (p) => (ox + (lon(p) - x0) * k * s).toFixed(1) + "," + (oy + (y1 - p[1]) * s).toFixed(1);
    for (const c of shapes) {
      const d = c.polys.map((poly) => poly.map((r) => "M" + r.map(pt).join("L") + "Z").join("")).join("");
      const path = svg("path", { d, class: "st cty", fill: fillFor(c.id) || cssVar("--band2", "#e4ebe8") });
      const t = svg("title", {});
      t.textContent = titleFor(c);
      path.appendChild(t);
      svgEl.appendChild(path);
    }
  }

  // ---- Rt ----------------------------------------------------------------------------
  let rt = null, rtDisease = null, rtZoom = null;
  const RT_MIN = 0.6, RT_MAX = 1.4;
  const rtPos = (v) => Math.max(0, Math.min(100, ((v - RT_MIN) / (RT_MAX - RT_MIN)) * 100));
  const RT_LABEL = { G: "Growing", g: "Likely growing", n: "Not changing", d: "Likely declining", D: "Declining" };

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
    const col = el("div", { class: "rt-col" }, rtHead());
    box.appendChild(col);
    rows.forEach((e) => {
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
      col.appendChild(el("div", { class: "rt-row" + (e.area === "US" ? " rt-us" : ""), "data-n": e.name },
        el("span", { class: "rt-name", text: e.name }),
        bar,
        el("span", { class: "rt-val", text: e.median.toFixed(2) }),
        el("span", { class: "visually-hidden", text: " (95% interval " + e.lower.toFixed(2) + " to " + e.upper.toFixed(2) + ", " + e.category + ")" })));
    });
  }

  const rtCounties = () => (rt.counties && rt.counties[rtDisease]) || null;

  function rtMap() {
    $("rt-zoom").hidden = true;
    rtZoom = null;
    setView("rt", { rt: rtDisease });
    const by = {};
    for (const e of rt.estimates) if (e.disease === rtDisease) by[e.name] = e;
    drawMap($("rt-map"), (n) => by[n] && TREND_COLOR[by[n].category.toLowerCase()],
      (n) => by[n] ? n + ": Rt " + by[n].median.toFixed(2) + " (" + by[n].lower.toFixed(2) + "–" + by[n].upper.toFixed(2) + "), " + by[n].category.toLowerCase() : n + ": no estimate",
      rtCounties() ? (n) => rtZoomTo(n) : null);
    legend($("rt-legend"), TREND.concat([["No estimate", NO_DATA]]));
  }

  async function rtZoomTo(name) {
    const fips = FIPS[name], codes = rtCounties();
    if (!fips || !codes) return;
    const shapes = await loadCounties();
    if (!shapes) return;
    rtZoom = name;
    const est = rt.estimates.find((e) => e.name === name);
    setView("rt", { rt: rtDisease, state: est ? est.area : name });
    $("rt-zoom").hidden = false;
    $("rt-zoom-title").textContent = name + " · " + rtDisease + " · by county (HSA)";
    drawCounties($("rt-map"), fips, (id) => codes[id] && TREND_COLOR[RT_LABEL[codes[id]].toLowerCase()],
      (c) => c.name + " County: " + (codes[c.id] ? RT_LABEL[codes[c.id]].toLowerCase() : "not estimated"));
    legend($("rt-legend"), TREND.concat([["Not estimated", "#e4ebe8"]]));
    const row = $("rt-rows").querySelector('[data-n="' + CSS.escape(name) + '"]');
    if (row) {
      $("rt-rows").querySelectorAll(".rt-row.sel").forEach((r) => r.classList.remove("sel"));
      row.classList.add("sel");
      row.parentNode.parentNode.scrollTop = row.offsetTop - row.parentNode.parentNode.offsetTop - 40;
    }
  }

  function setupRt() {
    const group = $("rt-disease");
    clear(group);
    if (!rt || !rt.estimates.length) { $("rt-rows").appendChild(el("p", { class: "empty", text: "No Rt estimates yet." })); return; }
    $("rt-meta").textContent = "CDC CFA, " + fmtDate(rt.origin_date, { year: "numeric" }) + ". 95% intervals.";
    rt.diseases.forEach((d, i) => group.appendChild(el("button", { type: "button", "aria-pressed": String(i === 0), "data-d": d, text: d })));
    rtDisease = rt.diseases[0];
    if (ADV_KEYS) {   // one disease per page: no switcher
      rtDisease = rt.diseases.find((d) => d === ADV_KEYS.rt) || rtDisease;
      group.hidden = true;
    }
    buttons(group, (b) => {
      rtDisease = b.dataset.d;
      renderRt(rtDisease);
      if (rtZoom && rtCounties()) rtZoomTo(rtZoom); else rtMap();
    });
    $("rt-back").addEventListener("click", rtMap);
    renderRt(rtDisease);
    rtMap();
  }

  // ---- wastewater -------------------------------------------------------------------
  let h5 = null, h5Sel = "US";
  let ww = null, wwVirus = null, wwSel = "US";
  const LV_COLORS = [cssVar("--band2", "#e4ebe8"), "#f6dde3", "#eba9b8", "#b42a45", "#6e1428"];

  function wwChart(series, weeks, cuts, label) {
    const W = 420, H = 200, L = 34, R = 8, T = 8, B = 22;
    const vals = series.filter((v) => v !== null && v !== undefined);
    const max = Math.max(cuts[2], ...vals) * 1.15;
    const x = (i) => L + (i / Math.max(weeks.length - 1, 1)) * (W - L - R);
    const y = (v) => T + (1 - Math.min(v, max) / max) * (H - T - B);
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "ww-svg", role: "img", "aria-label": label });
    // level bands, lightest at the bottom
    const edges = [0].concat(cuts, [max]);
    for (let i = 0; i < LEVELS.length; i++) {
      const lo = edges[i], hi = Math.min(edges[i + 1], max);
      if (lo >= max) break;
      g.appendChild(svg("rect", { x: L, y: y(hi), width: W - L - R, height: y(lo) - y(hi), fill: LV_COLORS[i], opacity: 0.35 }));
      const t = svg("text", { x: W - R - 4, y: y(hi) + 11, class: "ax", "text-anchor": "end" });
      t.textContent = LEVELS[i];
      g.appendChild(t);
    }
    let d = "";
    series.forEach((v, i) => { if (v !== null && v !== undefined) d += (d ? " L" : "M") + x(i).toFixed(1) + "," + y(v).toFixed(1); });
    g.appendChild(svg("path", { d, fill: "none", stroke: INK, "stroke-width": 1.8 }));
    series.forEach((v, i) => { if (v !== null && v !== undefined && i === series.length - 1) g.appendChild(svg("circle", { cx: x(i), cy: y(v), r: 3, fill: INK })); });
    const a = svg("text", { x: L, y: H - 6, class: "ax" }); a.textContent = fmtDate(weeks[0]);
    const z = svg("text", { x: W - R, y: H - 6, class: "ax", "text-anchor": "end" }); z.textContent = fmtDate(weeks[weeks.length - 1]);
    g.append(a, z);
    return g;
  }

  const wwPathogen = () => ww.pathogens.find((p) => p.id === wwVirus);
  const levelClass = (level) => "lv lv" + Math.max(0, LEVELS.indexOf(level));

  function wwMap() {
    const p = wwPathogen(), by = {};
    for (const s of p.states) by[s.name] = s;
    drawMap($("ww-map"), (n) => by[n] && LV_COLORS[Math.max(0, LEVELS.indexOf(by[n].level))],
      (n) => by[n] ? n + ": " + by[n].level + " (" + by[n].wval.toFixed(1) + "), " + by[n].sites + " sites" : n + ": no data",
      (n) => { const s = by[n]; if (s) wwDetail(s.area); });
    for (const path of $("ww-map").querySelectorAll(".st")) path.classList.toggle("sel", !!(by[path.dataset.n] && by[path.dataset.n].area === wwSel));
    legend($("ww-legend"), LEVELS.map((l, i) => [l, LV_COLORS[i]]).concat([["No data", NO_DATA]]));
  }

  function wwDetail(area) {
    wwSel = area;
    const p = wwPathogen(), name = WW_NAMES[p.id] || p.id;
    const s = area === "US" ? null : p.states.find((x) => x.area === area);
    if (area !== "US" && !s) { wwSel = "US"; return wwDetail("US"); }
    setView("wastewater", { wastewater: name, state: area === "US" ? "" : area });
    const level = s ? s.level : p.national_level;
    const series = s ? s.series : p.national;
    const box = $("ww-detail");
    clear(box);
    const pick = el("select", { id: "ww-pick" });
    pick.appendChild(el("option", { value: "US", text: "United States" }));
    p.states.slice().sort((a, b) => a.name.localeCompare(b.name)).forEach((x) => pick.appendChild(el("option", { value: x.area, text: x.name })));
    pick.value = area;
    pick.addEventListener("change", () => wwDetail(pick.value));
    box.appendChild(el("div", { class: "detail-head" },
      el("h3", { text: (s ? s.name : "United States") + ": " + name }),
      el("label", { class: "picker" }, "State ", pick)));
    const kv = el("div", { class: "flu-kv" });
    const rows = [[el("span", { class: levelClass(level) + " ww-level", text: level || "–" }), "level, week ending " + fmtDate(ww.latest_week)]];
    if (s) {
      rows.push([s.wval.toFixed(1), "viral activity level (WVAL)"], [String(s.sites), "sites reporting"],
        [s.change_3wk === null ? "–" : (s.change_3wk > 0 ? "+" : "") + Math.round(s.change_3wk * 100) + "%", "change over 3 weeks"]);
    }
    rows.forEach(([b, t]) => kv.appendChild(el("div", {}, typeof b === "string" ? el("b", { text: b }) : el("b", {}, b), el("span", { text: t }))));
    box.appendChild(kv);
    if (series && series.some((v) => v !== null && v !== undefined)) {
      box.appendChild(el("div", { class: "flu-chart" }, wwChart(series, ww.weeks, ww.cuts[p.id], (s ? s.name : "United States") + " " + name + " wastewater, last 26 weeks")));
    }
    wwMap();
  }

  function setupWastewater() {
    const group = $("ww-virus");
    clear(group);
    if (!ww || !ww.pathogens || !ww.pathogens.length) { $("ww-detail").appendChild(el("p", { class: "empty", text: "No wastewater data yet." })); return; }
    $("ww-meta").textContent = "CDC NWSS, week ending " + fmtDate(ww.latest_week, { year: "numeric" }) + ".";
    wwVirus = ww.pathogens[0].id;
    ww.pathogens.forEach((p, i) => group.appendChild(el("button", { type: "button", "aria-pressed": String(i === 0), "data-v": p.id, text: WW_NAMES[p.id] || p.id })));
    if (ADV_KEYS) {
      wwVirus = (ww.pathogens.find((p) => p.id === ADV_KEYS.ww) || ww.pathogens[0]).id;
      group.hidden = true;
    }
    buttons(group, (b) => { wwVirus = b.dataset.v; wwDetail(wwSel); });
    wwDetail("US");
  }

  // ---- avian influenza A(H5) in wastewater ----------------------------------------------
  // Sites tested and sites with an H5 detection, by week; the map shows the past six weeks.
  const H5_TESTED = matchMedia("(prefers-color-scheme: dark)").matches ? "#3a4744" : "#dde6e2";
  const h5State = (area) => (area === "US" ? h5.national : h5.states.find((x) => x.area === area));

  function h5Chart(e, label) {
    const W = 420, H = 160, L = 30, R = 8, T = 8, B = 22, n = h5.weeks.length;
    const max = Math.max(1, ...e.tested);
    const bw = (W - L - R) / n;
    const y = (v) => T + (1 - v / max) * (H - T - B);
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "ww-svg", role: "img", "aria-label": label });
    for (const v of [0, max]) {
      g.appendChild(svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: RULE, "stroke-width": 1 }));
      const t = svg("text", { x: L - 6, y: y(v) + 3, "text-anchor": "end", class: "ax" }); t.textContent = String(v); g.appendChild(t);
    }
    e.tested.forEach((v, i) => {
      if (!v) return;
      const x = L + i * bw + 1, w = Math.max(bw - 2, 1);
      g.appendChild(svg("rect", { x, y: y(v), width: w, height: y(0) - y(v), fill: H5_TESTED }));
      if (e.detected[i]) g.appendChild(svg("rect", { x, y: y(e.detected[i]), width: w, height: y(0) - y(e.detected[i]), fill: HOT }));
    });
    const a = svg("text", { x: L, y: H - 6, class: "ax" }); a.textContent = fmtDate(h5.weeks[0]);
    const z = svg("text", { x: W - R, y: H - 6, class: "ax", "text-anchor": "end" }); z.textContent = fmtDate(h5.weeks[n - 1]);
    g.append(a, z);
    return g;
  }

  function h5Map() {
    const by = {};
    for (const s of h5.states) by[s.name] = s;
    drawMap($("h5-map"), (n) => by[n] && (by[n].detected_recent ? HOT : H5_TESTED),
      (n) => by[n] ? n + ": H5 at " + by[n].detected_recent + " of " + by[n].sites_recent + " sites, past six weeks" : n + ": no H5 testing reported",
      (n) => { if (by[n]) h5Detail(by[n].area); });
    for (const path of $("h5-map").querySelectorAll(".st")) path.classList.toggle("sel", !!(by[path.dataset.n] && by[path.dataset.n].area === h5Sel));
    legend($("h5-legend"), [["H5 detected", HOT], ["Tested, not detected", H5_TESTED], ["No testing reported", NO_DATA]]);
  }

  function h5Detail(area) {
    const e = h5State(area);
    if (!e) return h5Detail("US");
    h5Sel = area;
    setView("h5", { h5: area === "US" ? "" : area });
    const name = area === "US" ? "United States" : e.name;
    const box = $("h5-detail");
    clear(box);
    const pick = el("select", { id: "h5-pick" });
    pick.appendChild(el("option", { value: "US", text: "United States" }));
    h5.states.slice().sort((a, b) => a.name.localeCompare(b.name)).forEach((x) => pick.appendChild(el("option", { value: x.area, text: x.name })));
    pick.value = area;
    pick.addEventListener("change", () => h5Detail(pick.value));
    box.appendChild(el("div", { class: "detail-head" }, el("h3", { text: name + ": A(H5) in wastewater" }), el("label", { class: "picker" }, "State ", pick)));
    const kv = el("div", { class: "flu-kv" });
    [[String(e.detected_recent), "sites with H5, past six weeks"], [String(e.sites_recent), "sites tested"],
     [e.last_detection ? fmtDate(e.last_detection) : "–", "last detection"]]
      .forEach(([b, t]) => kv.appendChild(el("div", {}, el("b", { text: b }), el("span", { text: t }))));
    box.appendChild(kv);
    box.appendChild(el("div", { class: "flu-chart" }, h5Chart(e, name + " H5 wastewater detections by week")));
    const key = el("ul", { class: "legend" });
    [["H5 detected", HOT], ["Tested", H5_TESTED]].forEach(([l, c]) => { const sw = el("span", { class: "sw sw-box" }); sw.style.background = c; key.appendChild(el("li", {}, sw, l)); });
    box.appendChild(el("p", { class: "fine", text: "Sites per week. Source: CDC NWSS." }));
    box.appendChild(key);
    h5Map();
  }

  function setupH5() {
    if (!h5 || !h5.national) return;
    $("h5").hidden = false;
    const n = h5.national, withH5 = h5.states.filter((x) => x.detected_recent).length;
    $("h5-lede").textContent = n.detected_recent
      ? "H5 found at " + n.detected_recent + " of " + n.sites_recent + " sites tested over the past six weeks, in " + withH5 + (withH5 === 1 ? " state." : " states.")
      : "No H5 found at any of the " + n.sites_recent + " sites tested over the past six weeks.";
    $("h5-meta").textContent = "CDC NWSS, week ending " + fmtDate(h5.latest_week, { year: "numeric" }) +
      ". Wastewater can't tell people from animals: H5 can come from birds, or from milk from infected cows.";
    h5Detail("US");
  }

  // ---- vaccination coverage ------------------------------------------------------------
  // Adults' flu and COVID-19 vaccination this season (NIS), and kindergarten MMR (SchoolVaxView). Lower coverage
  // gets the hotter color.
  let vx = null, vxSel = "US";
  const VX_COLORS = ["#6e1428", "#b42a45", "#eba9b8", "#f6dde3"];
  const pct = (v) => (v === null || v === undefined ? "–" : (Math.round(v * 10) / 10) + "%");
  const VX_NAMES = { covid: "COVID-19", flu: "flu" };

  function vxData() { return vx && ADV && vx[ADV]; }
  function vxValue(e) { return e.est; }
  function vxCuts(d) {
    const v = d.states.map(vxValue).filter((x) => x !== null).sort((a, b) => a - b);
    const q = (f) => Math.round(v[Math.floor(f * (v.length - 1))]);
    return [q(0.25), q(0.5), q(0.75)];
  }
  function vxColor(v, cuts) {
    if (v === null || v === undefined) return null;
    return VX_COLORS[cuts.filter((c) => v >= c).length];
  }

  function vxDetail(area) {
    const d = vxData();
    const e = area === "US" ? d.national : d.states.find((x) => x.area === area);
    if (!e) return vxDetail("US");
    vxSel = area;
    setView("vaccines", { vx: area === "US" ? "" : area });
    const name = area === "US" ? "United States" : e.name;
    const box = $("vx-detail");
    clear(box);
    const pick = el("select", { id: "vx-pick" });
    pick.appendChild(el("option", { value: "US", text: "United States" }));
    d.states.forEach((x) => pick.appendChild(el("option", { value: x.area, text: x.name })));
    pick.value = area;
    pick.addEventListener("change", () => vxDetail(pick.value));
    box.appendChild(el("div", { class: "detail-head" }, el("h3", { text: name }), el("label", { class: "picker" }, "State ", pick)));
    const kv = el("div", { class: "flu-kv" });
    const rows = [[pct(e.est), "adults vaccinated this season" + (e.ci ? " (±" + (Math.round(e.ci * 10) / 10) + ")" : "")],
      [pct(e.past), "at the same point last season"]];
    rows.forEach(([b, t]) => kv.appendChild(el("div", {}, el("b", { text: b }), el("span", { text: t }))));
    box.appendChild(kv);
    vxMap();
  }

  function vxMap() {
    const d = vxData(), cuts = vxCuts(d), by = {};
    for (const x of d.states) by[x.name] = x;
    drawMap($("vx-map"), (n) => by[n] && vxColor(vxValue(by[n]), cuts),
      (n) => n + ": " + (by[n] ? pct(vxValue(by[n])) : "no estimate"), (n) => { if (by[n]) vxDetail(by[n].area); });
    for (const path of $("vx-map").querySelectorAll(".st")) path.classList.toggle("sel", !!(by[path.dataset.n] && by[path.dataset.n].area === vxSel));
    legend($("vx-legend"), [["Under " + cuts[0] + "%", VX_COLORS[0]], [cuts[0] + "–" + cuts[1] + "%", VX_COLORS[1]],
      [cuts[1] + "–" + cuts[2] + "%", VX_COLORS[2]], [cuts[2] + "% or more", VX_COLORS[3]], ["No estimate", NO_DATA]]);
  }

  function setupVaccines() {
    const d = vxData();
    const noMap = () => ["vx-hint", "vx-mapwrap", "vx-legend"].forEach((id) => { $(id).hidden = true; });
    if (ADV === "rsv") {
      $("vx-lede").textContent = "CDC hasn't published state estimates of RSV vaccination for this season yet.";
      return noMap();
    }
    if (!d || !d.national) {
      $("vx-lede").textContent = "No vaccination data yet.";
      return noMap();
    }
    const n = d.national;
    $("vx-lede").textContent = pct(n.est) + " of US adults had this season's " + VX_NAMES[ADV] + " vaccine by " +
      fmtDate(d.week) + ", against " + pct(n.past) + " at the same point last season.";
    $("vx-meta").textContent = "CDC National Immunization Survey, adults 18 and older, self-reported, " + d.season.replace("-", "–") +
      " season. State estimates have wide margins.";
    vxDetail("US");
  }

  // advanced.html is now a stub: send old links to the disease page that holds the view they name
  function legacyTarget() {
    const q = new URLSearchParams(window.location.search), h = window.location.hash;
    const pick = (v) => ({ "covid-19": "covid", "sars-cov-2": "covid", influenza: "flu", "influenza a": "flu",
      "influenza a virus": "flu", rsv: "rsv" })[String(v || "").toLowerCase()];
    if (q.get("flu") || q.get("h5") || h === "#flu" || h === "#h5") return "flu";
    return pick(q.get("rt")) || pick(q.get("wastewater")) || "covid";
  }

  async function main() {
    if (!ADV) {
      window.location.replace("/advanced/" + legacyTarget() + "/" + window.location.search + window.location.hash);
      return;
    }
    // only the files this page draws, all at once, with the map shapes alongside (they rarely change, so the
    // browser's normal cache applies to them)
    const resp = !!ADV_KEYS;
    const want = (cond, name) => (cond ? load(name) : Promise.resolve(null));
    const shapes = fetch("/assets/geo/states.json").then((r) => (r.ok ? r.json() : null)).catch(() => null);
    [fc, rt, ww, flu, h5, vx, PATHS] = await Promise.all([
      want(resp, "forecasts.json"), want(resp, "rt.json"), want(resp, "wastewater.json"),
      want(ADV === "flu", "flu.json"), want(ADV === "flu", "h5.json"), want(ADV !== "rsv", "vaccines.json"), shapes]);
    learnPostal();
    const stamps = [fc, rt, ww, vx].filter(Boolean).map((o) => o.generated).sort();
    $("strip-updated").textContent = stamps.length ? "Updated " + fmtDate(stamps[stamps.length - 1], { year: "numeric" }) : "";
    if (resp) {
      buttons($("fc-target"), (b) => { fcKey = b.dataset.target; renderForecasts(); });
      renderForecasts();
      setupFcPick();
      setupRt();
      setupWastewater();
    }
    if (ADV === "flu") { setupFlu(); setupH5(); }
    setupVaccines();
    // the jump list keeps only sections that have something to show
    document.querySelectorAll(".adv-toc a").forEach((a) => {
      const sec = document.getElementById(a.dataset.sec);
      a.hidden = !sec || sec.hidden || !!sec.closest("[hidden]");
    });
    markToc();
    await openFromUrl();
    ready = true;
    document.querySelectorAll("button.share").forEach((b) => b.addEventListener("click", () => share(b)));
  }

  // The jump list marks the section you're reading: the last one whose top has scrolled past the list.
  function markToc() {
    const links = [...document.querySelectorAll(".adv-toc a")].filter((a) => !a.hidden);
    if (!links.length) return;
    const update = () => {
      let cur = links[0];
      for (const a of links) {
        const sec = document.getElementById(a.dataset.sec);
        if (sec && sec.getBoundingClientRect().top <= 80) cur = a;
      }
      if (cur.hasAttribute("aria-current")) return;
      links.forEach((a) => { if (a === cur) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current"); });
      const toc = cur.parentElement;   // keep the marked link in view when the list is wider than the screen
      if (cur.offsetLeft < toc.scrollLeft || cur.offsetLeft + cur.offsetWidth > toc.scrollLeft + toc.clientWidth)
        toc.scrollLeft = cur.offsetLeft - 16;
    };
    window.addEventListener("scroll", update, { passive: true });
    update();
  }

  // Open the view a shared link names. State codes are postal codes (TX); names work too.
  async function openFromUrl() {
    const q = new URLSearchParams(window.location.search);
    const same = (a, b) => String(a || "").toLowerCase() === String(b || "").toLowerCase();
    if (fc && q.get("fc")) {
      const n = Object.keys(POSTAL).find((k) => same(POSTAL[k], q.get("fc")) || same(k, q.get("fc")));
      if (n) await selectFc(POSTAL[n]);
    }
    if (flu && flu.states && (q.get("flu") || q.get("source"))) {
      if (q.get("source") === "model" && !$("flu-source").hidden) {
        fluSrc = "model";
        press($("flu-source"), "s", "model");
        fluText();
      }
      const code = Object.keys(flu.states).find((k) => k !== "US" &&
        (same(POSTAL[flu.states[k].name], q.get("flu")) || same(flu.states[k].name, q.get("flu"))));
      selectFlu(code || "US");
    }
    if (rt && rt.estimates && rt.estimates.length && q.get("rt")) {
      const d = rt.diseases.find((x) => same(x, q.get("rt")));
      if (d) { rtDisease = d; press($("rt-disease"), "d", d); renderRt(d); rtMap(); }
      const st = q.get("state") && rt.estimates.find((e) => e.area !== "US" && (same(e.area, q.get("state")) || same(e.name, q.get("state"))));
      if (st) await rtZoomTo(st.name);
    }
    if (ww && ww.pathogens && ww.pathogens.length && q.get("wastewater")) {
      const p = ww.pathogens.find((x) => same(x.id, q.get("wastewater")) || same(WW_NAMES[x.id], q.get("wastewater")));
      if (p) { wwVirus = p.id; press($("ww-virus"), "v", p.id); }
      const st = wwPathogen().states.find((x) => same(x.area, q.get("state")) || same(x.name, q.get("state")));
      wwDetail(st ? st.area : "US");
    }
    const vd = vxData();
    if (vd && vd.national && q.get("vx")) {
      const st = vd.states.find((x) => same(x.area, q.get("vx")) || same(x.name, q.get("vx")));
      if (st) vxDetail(st.area);
    }
    if (ADV === "flu" && h5 && h5.national && q.get("h5")) {
      const st = h5.states.find((x) => same(x.area, q.get("h5")) || same(x.name, q.get("h5")));
      if (st) h5Detail(st.area);
    }
    // the sections above the target grew while loading, so scroll again once everything is drawn
    const target = window.location.hash && document.getElementById(window.location.hash.slice(1));
    if (target) target.scrollIntoView();
  }
  document.addEventListener("DOMContentLoaded", main);
})();
