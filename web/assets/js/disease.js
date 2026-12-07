/* Endemicity · disease pages
 * The page arrives with the US chart drawn. Picking a state redraws the chart and the numbers from
 * data/areas/<state>.json, with the same geometry as the server-side drawing. Watchlist diseases
 * (data-kind="watch") draw weekly bars from the file's "watch" block instead of the baseline band.
 * Respiratory viruses (data-kind="resp") are drawn here for every area, from the forecast hub, wastewater
 * and Rt files: weekly hospital admissions with the ensemble's 3-week forecast.
 */
"use strict";

(function () {
  const NS = "http://www.w3.org/2000/svg";
  const STATUS = {
    above: ["Above baseline", "st-above"], below: ["Below baseline", "st-below"], normal: ["At baseline", ""],
    sparse: ["Too few to compare", ""], no_history: ["No baseline", ""], incomplete: ["Data missing", ""],
  };
  const MONTHS = [[0, "Jan"], [3, "Apr"], [6, "Jul"], [9, "Oct"]];
  const W = 720, H = 250, LEFT = 56;

  function niceMax(v) {
    if (v <= 0) return 1;
    const mag = Math.pow(10, Math.floor(Math.log10(v)));
    for (const step of [1, 2, 2.5, 5, 10]) if (step * mag >= v) return step * mag;
    return 10 * mag;
  }
  function node(tag, attrs, text) {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function path(values, x, y) {
    let d = "", pen = false;
    values.forEach((v, i) => {
      if (v === null || v === undefined) { pen = false; return; }
      d += (pen ? " L" : " M") + x(i).toFixed(1) + "," + y(v).toFixed(1);
      pen = true;
    });
    return d.trim();
  }
  function band(lo, hi, x, y) {
    let d = "", run = [];
    const flush = () => {
      if (run.length > 1) {
        d += " M" + run.map((i) => x(i).toFixed(1) + "," + y(hi[i]).toFixed(1)).join(" L");
        d += " L" + run.slice().reverse().map((i) => x(i).toFixed(1) + "," + y(lo[i]).toFixed(1)).join(" L") + " Z";
      }
      run = [];
    };
    lo.forEach((v, i) => { if (v === null || hi[i] === null) flush(); else run.push(i); });
    flush();
    return d.trim();
  }
  function chart(season, status) {
    const vals = season.band_hi.concat(season.this_year).filter((v) => v !== null);
    const top = niceMax(Math.max(1, ...vals) * 1.05);
    const n = season.band_hi.length;
    const x = (i) => LEFT + (i * W) / Math.max(n - 1, 1);
    const y = (v) => 16 + H - (v / top) * H;
    const svg = node("svg", { class: "dz-chart", viewBox: `0 0 ${LEFT + W + 8} ${H + 50}`, role: "img",
      "aria-label": "Weekly cases this year against the baseline range" });
    for (const t of [0, top / 2, top]) {
      svg.appendChild(node("line", { class: "dz-grid", x1: LEFT, x2: LEFT + W, y1: y(t).toFixed(1), y2: y(t).toFixed(1) }));
      svg.appendChild(node("text", { class: "dz-tick", x: LEFT - 8, y: (y(t) + 4).toFixed(1), "text-anchor": "end" },
        t >= 1000 ? Math.round(t / 100) / 10 + "k" : String(Math.round(t * 100) / 100)));
    }
    svg.appendChild(node("path", { class: "dz-band", d: band(season.band_lo, season.band_hi, x, y) }));
    svg.appendChild(node("path", { class: "dz-med", d: path(season.median, x, y) }));
    const cls = status === "above" ? "dz-line up" : status === "below" ? "dz-line down" : "dz-line";
    svg.appendChild(node("path", { class: cls, d: path(season.this_year, x, y) }));
    for (const [m, lab] of MONTHS) svg.appendChild(node("text", { class: "dz-tick", x: x(Math.round((m * n) / 12)).toFixed(1), y: H + 40 }, lab));
    return svg;
  }
  // Weekly counts as bars, for watchlist diseases (too rare for a baseline); same geometry as bars_svg.
  function bars(weekly) {
    const n = weekly.length, h = 200, bw = W / Math.max(n, 1);
    const top = niceMax(Math.max(1, ...weekly.filter((v) => v)));
    const y = (v) => 16 + h - (v / top) * h;
    const svg = node("svg", { class: "dz-chart", viewBox: `0 0 ${LEFT + W + 8} ${h + 50}`, role: "img", "aria-label": "Weekly cases this year" });
    for (const t of [0, top]) {
      svg.appendChild(node("line", { class: "dz-grid", x1: LEFT, x2: LEFT + W, y1: y(t).toFixed(1), y2: y(t).toFixed(1) }));
      svg.appendChild(node("text", { class: "dz-tick", x: LEFT - 8, y: (y(t) + 4).toFixed(1), "text-anchor": "end" },
        t >= 1000 ? Math.round(t / 100) / 10 + "k" : String(Math.round(t * 100) / 100)));
    }
    weekly.forEach((v, i) => {
      if (v) svg.appendChild(node("rect", { class: "dz-bar", x: (LEFT + i * bw + 1).toFixed(1), y: y(v).toFixed(1),
        width: Math.max(bw - 2, 0.5).toFixed(1), height: (16 + h - y(v)).toFixed(1) }));
    });
    for (const [m, lab] of MONTHS) svg.appendChild(node("text", { class: "dz-tick", x: (LEFT + Math.round((m * n) / 12) * bw).toFixed(1), y: h + 40 }, lab));
    return svg;
  }

  // A watchlist disease in one area. An area with nothing in the file has had no cases this year or last.
  function showWatch(area, did, panel) {
    const w = (area.watch || {})[did];
    const weekly = w ? w.weekly : [];
    const last4 = weekly.filter((v, i) => i < (area.current || [0, 0])[1]).slice(-4).filter((v) => v !== null);
    document.getElementById("dz-chart").replaceChildren(w && weekly.some((v) => v) ? bars(weekly) : empty("No weekly cases reported here this year."));
    document.getElementById("dz-ytd").textContent = fmt(w ? w.ytd : 0);
    document.getElementById("dz-prev").textContent = fmt(w ? w.prev_ytd : 0);
    document.getElementById("dz-last4").textContent = panel.dataset.late ? "–" : fmt(last4.length ? last4.reduce((a, b) => a + b, 0) : 0);
  }
  function empty(text) {
    const p = document.createElement("p");
    p.className = "empty";
    p.textContent = text;
    return p;
  }

  const fmt = (n) => (n === null || n === undefined ? "–" : Math.round(n).toLocaleString("en-US"));

  // ---- respiratory viruses ----
  const cache = {};
  async function getJson(name) {
    if (!(name in cache)) {
      cache[name] = fetch("/data/" + name, { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
    }
    return cache[name];
  }
  const shortDay = (iso) => new Date(iso + "T12:00:00Z").toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });

  function respChart(observed, ensemble) {
    observed = observed.slice(-16);   // the same window as the forecast cards on Advanced
    const fc = ensemble.filter((f) => f.q50 !== undefined && f.q50 !== null);
    const dates = [...new Set(observed.map((o) => o[0]).concat(fc.map((f) => f.date)))].sort();
    const peak = Math.max(1, ...observed.map((o) => o[1]), ...fc.map((f) => f.q975 ?? f.q50));
    const mag = Math.pow(10, Math.floor(Math.log10(peak)));
    const h = 200, top = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((k) => k * mag).find((v) => v >= peak);
    const LEFT = 84, W = 636;   // wider left margin: the tick labels are large on a phone
    const x = (d) => LEFT + (dates.indexOf(d) / Math.max(dates.length - 1, 1)) * W;
    const y = (v) => 16 + h - (v / top) * h;
    const svg = node("svg", { class: "dz-chart", viewBox: `0 0 ${LEFT + W + 8} ${h + 50}`, role: "img",
      "aria-label": "Weekly hospital admissions and forecast" });
    for (const t of [0, top / 2, top]) {
      svg.appendChild(node("line", { class: "dz-grid", x1: LEFT, x2: LEFT + W, y1: y(t).toFixed(1), y2: y(t).toFixed(1) }));
      svg.appendChild(node("text", { class: "dz-tick", x: LEFT - 8, y: (y(t) + 4).toFixed(1), "text-anchor": "end" },
        t >= 1000 ? Math.round(t / 100) / 10 + "k" : String(Math.round(t * 100) / 100)));
    }
    const area = (lo, hi, cls) => {
      const pts = fc.filter((f) => f[lo] !== undefined && f[hi] !== undefined);
      if (!pts.length) return;
      const up = pts.map((f) => x(f.date).toFixed(1) + "," + y(f[hi]).toFixed(1));
      const dn = pts.slice().reverse().map((f) => x(f.date).toFixed(1) + "," + y(f[lo]).toFixed(1));
      svg.appendChild(node("polygon", { class: cls, points: up.concat(dn).join(" ") }));
    };
    area("q025", "q975", "dz-fc95");
    area("q25", "q75", "dz-fc50");
    if (observed.length) {
      svg.appendChild(node("path", { class: "dz-line", d: observed.map((o, i) => (i ? "L" : "M") + x(o[0]).toFixed(1) + "," + y(o[1]).toFixed(1)).join(" ") }));
      const last = observed[observed.length - 1];
      if (fc.length) {
        const pts = [[last[0], last[1]]].concat(fc.map((f) => [f.date, f.q50]));
        svg.appendChild(node("path", { class: "dz-fc-med", d: pts.map((p, i) => (i ? "L" : "M") + x(p[0]).toFixed(1) + "," + y(p[1]).toFixed(1)).join(" ") }));
      }
    }
    // first week, last reported week, last forecast week; the middle one is dropped when it would crowd the end
    const lastObs = observed.length ? observed[observed.length - 1][0] : null;
    const crowded = lastObs && x(dates[dates.length - 1]) - x(lastObs) < 150;
    const ticks = [dates[0], crowded ? null : lastObs, dates[dates.length - 1]].filter(Boolean);
    [...new Set(ticks)].forEach((d, i, arr) => svg.appendChild(node("text", { class: "dz-tick", x: x(d).toFixed(1), y: h + 40,
      "text-anchor": i === 0 ? "start" : i === arr.length - 1 ? "end" : "middle" }, shortDay(d))));
    return svg;
  }

  async function showResp(code, panel) {
    const box = document.getElementById("dz-chart");
    const set = (id, v) => { const n = document.getElementById(id); if (n) n.textContent = v; };
    const [fc, ww, rt] = await Promise.all(["forecasts.json", "wastewater.json", "rt.json"].map(getJson));
    const hub = fc && fc.hubs.find((h) => h.id === panel.dataset.hub);
    let t = hub && hub.targets.hosp;
    if (t && code !== "US") {
      const st = await getJson("forecasts_states.json");
      t = st && st.hubs[panel.dataset.hub] && st.hubs[panel.dataset.hub].hosp && st.hubs[panel.dataset.hub].hosp[code];
    }
    const obs = (t && t.observed) || [], ens = (t && t.ensemble) || [];
    if (!obs.length && !ens.length) {
      box.replaceChildren(empty("No hospital data for this area yet."));
      ["dz-last", "dz-chg", "dz-fc"].forEach((id) => set(id, "–"));
    } else {
      box.replaceChildren(respChart(obs, ens));
      const last = obs.length ? obs[obs.length - 1][1] : null, before = obs.length >= 4 ? obs[obs.length - 4][1] : null;
      set("dz-last", fmt(last));
      set("dz-chg", before ? (last >= before ? "Up " : "Down ") + Math.abs(Math.round(100 * (last - before) / before)) + "%" : "–");
      const end = ens.filter((f) => f.q50 !== undefined).slice(-1)[0];
      set("dz-fc", end ? fmt(end.q50) : "–");
    }
    const p = ww && ww.pathogens.find((x) => x.id === panel.dataset.ww);
    const s = p && (code === "US" ? { level: p.national_level } : p.states.find((x) => x.area === code));
    set("dz-ww", (s && s.level) || "–");
    const e = rt && rt.estimates.find((x) => x.disease === panel.dataset.rt && x.area === code);
    set("dz-rt", e ? e.median.toFixed(2) : "–");
  }

  async function show(code, did, panel) {
    if (panel.dataset.kind === "resp") return showResp(code, panel);
    const box = document.getElementById("dz-chart");
    try {
      const r = await fetch("/data/areas/" + encodeURIComponent(code) + ".json", { cache: "no-cache" });
      if (!r.ok) throw new Error(r.status);
      const area = await r.json();
      if (panel.dataset.kind === "watch") {
        if (!area.watch) throw new Error("no data");
        showWatch(area, did, panel);
        return;
      }
      const res = area.results[did], season = area.season[did];
      if (!res || !season) throw new Error("no data");
      box.replaceChildren(chart(season, res.status));
      const [label, cls] = STATUS[res.status] || ["Can't compare", ""];
      const st = document.getElementById("dz-status");
      st.textContent = label; st.className = cls;
      document.getElementById("dz-last4").textContent = fmt(res.current);
      document.getElementById("dz-mean").textContent = fmt(res.mean);
      const ratio = document.getElementById("dz-ratio");
      ratio.textContent = res.ratio ? res.ratio.toFixed(1) + "×" : "–";
      ratio.className = "dz-stat-v " + cls;
    } catch (e) {
      box.replaceChildren(empty("No data for this area."));
      for (const id of ["dz-last4", "dz-mean", "dz-ratio", "dz-ytd", "dz-prev"]) {
        const n = document.getElementById(id);
        if (n) n.textContent = "–";
      }
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("dz"), pick = document.getElementById("dz-area");
    if (!panel || !pick) return;
    const did = panel.dataset.disease;
    const fromUrl = new URLSearchParams(window.location.search).get("area");
    if (fromUrl && [...pick.options].some((o) => o.value === fromUrl)) {
      pick.value = fromUrl;
      if (fromUrl !== "US") show(fromUrl, did, panel);
    }
    if (panel.dataset.kind === "resp" && pick.value === "US") show("US", did, panel);   // drawn here, not by the build
    pick.addEventListener("change", () => {
      const url = new URL(window.location.href);
      if (pick.value === "US") url.searchParams.delete("area"); else url.searchParams.set("area", pick.value);
      history.replaceState(null, "", url);
      show(pick.value, did, panel);
    });
  });
})();
