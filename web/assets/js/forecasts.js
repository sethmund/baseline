/* Endemicity · Forecasts page: forecast hub ensembles, state flu forecast, Rt, wastewater. Text from data is inserted as text only. */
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

  // ---- shared state map ----------------------------------------------------------------
  // geometry: assets/geo/states.json, state name -> SVG path (Albers USA with AK, HI and PR insets)
  let PATHS = null;
  function drawMap(svgEl, fillFor, titleFor, onPick) {
    clear(svgEl);
    for (const [name, d] of Object.entries(PATHS || {})) {
      const path = svg("path", { d, class: "st", fill: fillFor(name) || "#e6e4dc", tabindex: onPick ? 0 : -1, "data-n": name });
      const t = svg("title", {});
      t.textContent = titleFor(name);
      path.appendChild(t);
      svgEl.appendChild(path);
    }
    if (onPick && !svgEl.dataset.wired) {
      svgEl.dataset.wired = "1";
      const pick = (e) => { const p = e.target.closest(".st"); if (p) onPick(p.dataset.n); };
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
  const TREND = [["Declining", "#1e4fb8"], ["Likely declining", "#8fa9dc"], ["Not changing", "#dddad0"],
    ["Likely growing", "#f2a07b"], ["Growing", "#e2551f"]];
  const TREND_COLOR = Object.fromEntries(TREND.map(([k, c]) => [k.toLowerCase(), c]));   // CFA capitalizes these differently

  // ---- state flu forecast ------------------------------------------------------------
  // Two sources: the CDC FluSight ensemble (default) and my model (optional).
  let flu = null, fluMeasure = "rate", fluWeek = 1, fluSel = "US", fluSrc = "ens";
  const RATE = [[0.5, "#f7e3d6"], [1, "#f4c4a6"], [2, "#ee9a70"], [3, "#e2551f"], [5, "#b23a10"], [Infinity, "#6e2208"]];
  const RATE_L = ["under 0.5", "0.5–1", "1–2", "2–3", "3–5", "5 or more"];
  const CHG = [[-30, "#1e4fb8"], [-10, "#8fa9dc"], [10, "#dddad0"], [30, "#f2a07b"], [Infinity, "#e2551f"]];
  const CHG_L = ["down 30% or more", "down 10–30%", "within 10%", "up 10–30%", "up 30% or more"];
  const ENS_TREND = [["Large decrease", "#1e4fb8"], ["Decrease", "#8fa9dc"], ["Stable", "#dddad0"],
    ["Increase", "#f2a07b"], ["Large increase", "#e2551f"]];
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
  function lastObs(st) {
    for (let i = st.hosp.length - 1; i >= 0; i--) if (st.hosp[i] !== null) return [i, st.hosp[i]];
    return null;
  }
  function fluChart(st) {
    const s = src(st), fc = s.fc.filter((f) => f && f[2] !== null);
    const W = 760, H = 260, L = 52, R = 10, T = 12, B = 26;
    const n = st.hosp.length, N = n + st.fc_dates.length;
    const ensMed = (st.ens_fc || []).map((f) => (f ? f[2] : null));
    const vals = st.hosp.filter((v) => v !== null).concat(fc.map((f) => f[3]),
      isEns() ? [] : st.fit.map((f) => f[1]).concat(ensMed.filter((v) => v !== null)));
    const top = Math.max(5, ...vals) * 1.15, step = niceStep(top, 4), max = Math.ceil(top / step) * step;
    const x = (i) => L + (i / (N - 1)) * (W - L - R), y = (v) => T + (1 - Math.min(v, max) / max) * (H - T - B);
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "fc-svg flu-svg", role: "img",
      "aria-label": st.name + " flu admissions and " + (isEns() ? "FluSight ensemble" : "model") + " forecast" });
    for (let v = 0; v <= max + step / 2; v += step) {
      g.appendChild(svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: v ? RULE : INK, "stroke-width": v ? 1 : 1.2 }));
      const t = svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end", class: "ax" });
      t.textContent = v >= 1000 ? fmtN(v / 1000, v % 1000 ? 1 : 0) + "k" : fmtN(v);
      g.appendChild(t);
    }
    const dates = st.dates.concat(st.fc_dates);
    dates.forEach((d, i) => {
      if ((N - 1 - i) % 6) return;
      const t = svg("text", { x: x(i), y: H - 6, "text-anchor": i === N - 1 ? "end" : "middle", class: "ax" });
      t.textContent = fmtDate(d);
      g.appendChild(t);
    });
    g.appendChild(svg("line", { x1: x(n - 0.5), x2: x(n - 0.5), y1: T, y2: H - B, stroke: GREY, "stroke-dasharray": "3 3" }));
    const pts = (arr) => arr.map(([i, v]) => x(i) + "," + y(v)).join(" ");
    // the fan starts from the model's fitted value, or for the ensemble from the last reported count
    const anchor = isEns() ? lastObs(st) : [n - 1, st.fit[n - 1][1]];
    const fcPts = (q) => s.fc.map((f, h) => (f && f[q] !== null ? [n + h, f[q]] : null)).filter(Boolean);
    const band = (a, b) => pts((anchor ? [anchor] : []).concat(fcPts(a))) + " " + pts(fcPts(b).reverse());
    if (!isEns()) {
      g.appendChild(svg("polygon", { points: pts(st.fit.map((f, i) => [i, f[0]])) + " " + pts(st.fit.map((f, i) => [i, f[2]]).reverse()), fill: HOT, opacity: 0.1 }));
    }
    if (fc.length) {
      g.appendChild(svg("polygon", { points: band(0, 4), fill: HOT, opacity: 0.16 }));
      g.appendChild(svg("polygon", { points: band(1, 3), fill: HOT, opacity: 0.32 }));
      g.appendChild(svg("polyline", { points: pts((anchor ? [anchor] : []).concat(fcPts(2))), fill: "none", stroke: HOT, "stroke-width": 2.2, "stroke-dasharray": "5 3" }));
    }
    st.hosp.forEach((v, i) => { if (v !== null) g.appendChild(svg("circle", { cx: x(i), cy: y(v), r: 2.6, fill: INK })); });
    g.appendChild(svg("polyline", { points: pts(st.hosp.map((v, i) => [i, v]).filter((p) => p[1] !== null)), fill: "none", stroke: INK, "stroke-width": 1.2 }));
    if (!isEns()) {
      ensMed.forEach((v, h) => { if (v !== null) g.appendChild(svg("circle", { cx: x(n + h), cy: y(v), r: 4, fill: "none", stroke: BLUE, "stroke-width": 2 })); });
    }
    return g;
  }
  function chartLegend() {
    const box = $("flu-chart-legend");
    clear(box);
    const items = [["sw-obs", "Reported (NHSN)"], ["sw-med", isEns() ? "FluSight ensemble median" : "Model median"],
      ["sw-50", "50% interval"], ["sw-95", "95% interval"]];
    if (!isEns()) items.push(["sw-ens", "FluSight ensemble median"]);
    items.forEach(([c, t]) => box.appendChild(el("li", {}, el("span", { class: "sw " + c }), t)));
  }
  function selectFlu(code) {
    fluSel = code;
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
    const c = $("flu-chart");
    clear(c);
    c.appendChild(fluChart(st));
    chartLegend();
    paintFlu();
  }
  function fluText() {
    const us = flu.states.US, s = src(us), last = us.fc_dates.length - 1;
    const codes = Object.keys(flu.states).filter((k) => k !== "US");
    const q = at(s.fc, last);
    const chg = q && us.last ? 100 * (q[2] - us.last) / us.last : null;
    const head = chg === null ? "" : "US flu admissions are forecast to " + (chg >= 0 ? "rise" : "fall") + " about " +
      fmtN(Math.abs(chg)) + "% by the week ending " + fmtDate(us.fc_dates[last]) + ". ";
    if (isEns()) {
      const up = codes.filter((k) => /increase/i.test(flu.states[k].ens_trend || "")).length;
      const down = codes.filter((k) => /decrease/i.test(flu.states[k].ens_trend || "")).length;
      $("flu-lede").textContent = head + "The FluSight ensemble's most likely 2-week change is an increase in " + up + " of " +
        codes.length + " states and territories, and a decrease in " + down + ".";
      $("flu-meta").textContent = "Forecast: CDC FluSight ensemble, reference date " + fmtDate(flu.reference_date, { year: "numeric" }) +
        ". Trend is the ensemble's most likely rate-change category two weeks out.";
      return;
    }
    const growing = codes.filter((k) => /growing/i.test(flu.states[k].trend)).length;
    const declining = codes.filter((k) => /declining/i.test(flu.states[k].trend)).length;
    $("flu-lede").textContent = head + "In " + growing + " of " + codes.length +
      " states and territories flu is growing or likely growing, and in " + declining + " it is declining or likely declining.";
    const bt = flu.backtest && flu.backtest.models;
    const rel = (id) => (bt || []).find((m) => m.model === id);
    const me = rel("joint"), ens = rel("FluSight-ensemble");
    $("flu-meta").textContent = "Model: joint latent-incidence model of NHSN admissions, influenza A wastewater and ILINet, data through the week ending " +
      fmtDate(flu.data_through, { year: "numeric" }) + "." + (me && ens ? " In backtesting over 32 weeks its error was " + me.rel_wis.toFixed(2) +
      "× the FluSight baseline model's, against " + ens.rel_wis.toFixed(2) + "× for the FluSight ensemble, so treat it as a second opinion." : "");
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
    us.fc_dates.forEach((d, i) => weeks.appendChild(el("button", { type: "button", "data-w": i, "aria-pressed": String(i === fluWeek), text: "Week of " + fmtDate(d) })));
    buttons(weeks, (b) => { fluWeek = +b.dataset.w; paintFlu(); });
    buttons($("flu-measure"), (b) => { fluMeasure = b.dataset.m; paintFlu(); });
    const pick = $("flu-pick");
    ["US"].concat(codes).forEach((k) => pick.appendChild(el("option", { value: k, text: flu.states[k].name })));
    pick.addEventListener("change", () => selectFlu(pick.value));
    fluText();
    selectFlu("US");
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

  function rtMap(disease) {
    const by = {};
    for (const e of rt.estimates) if (e.disease === disease) by[e.name] = e;
    drawMap($("rt-map"), (n) => by[n] && TREND_COLOR[by[n].category.toLowerCase()],
      (n) => by[n] ? n + ": Rt " + by[n].median.toFixed(2) + " (" + by[n].lower.toFixed(2) + "–" + by[n].upper.toFixed(2) + "), " + by[n].category.toLowerCase() : n + ": no estimate");
    legend($("rt-legend"), TREND.concat([["No estimate", "#f1f0ea"]]));
  }

  function setupRt() {
    const group = $("rt-disease");
    clear(group);
    if (!rt || !rt.estimates.length) { $("rt-rows").appendChild(el("p", { class: "empty", text: "No Rt estimates yet." })); return; }
    $("rt-meta").textContent = "CDC CFA estimates from ED visits, as of " + fmtDate(rt.origin_date, { year: "numeric" }) +
      ". Bars are 95% intervals; orange when infections are probably growing, blue when probably declining.";
    rt.diseases.forEach((d, i) => group.appendChild(el("button", { type: "button", "aria-pressed": String(i === 0), "data-d": d, text: d })));
    buttons(group, (b) => { renderRt(b.dataset.d); rtMap(b.dataset.d); });
    renderRt(rt.diseases[0]);
    rtMap(rt.diseases[0]);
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
    [fc, rt, ww, flu] = await Promise.all(["forecasts.json", "rt.json", "wastewater.json", "flu.json"].map(load));
    try {
      const r = await fetch("assets/geo/states.json");
      PATHS = r.ok ? await r.json() : null;
    } catch (e) { PATHS = null; }
    const stamps = [fc, rt, ww].filter(Boolean).map((o) => o.generated).sort();
    $("strip-updated").textContent = stamps.length ? "Updated " + fmtDate(stamps[stamps.length - 1], { year: "numeric" }) : "";
    buttons($("fc-target"), (b) => { fcKey = b.dataset.target; renderForecasts(); });
    renderForecasts();
    setupFlu();
    setupRt();
    setupWastewater();
  }
  document.addEventListener("DOMContentLoaded", main);
})();
