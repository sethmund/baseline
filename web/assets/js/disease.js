/* Endemicity · disease pages
 * The page arrives with the US chart drawn. Picking a state redraws the chart and the numbers from
 * data/areas/<state>.json, with the same geometry as the server-side drawing.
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
  const fmt = (n) => (n === null || n === undefined ? "–" : Math.round(n).toLocaleString("en-US"));

  async function show(code, did) {
    const box = document.getElementById("dz-chart");
    try {
      const r = await fetch("/data/areas/" + encodeURIComponent(code) + ".json", { cache: "no-cache" });
      if (!r.ok) throw new Error(r.status);
      const area = await r.json();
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
      const p = document.createElement("p");
      p.className = "empty";
      p.textContent = "No data for this area.";
      box.replaceChildren(p);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const panel = document.getElementById("dz"), pick = document.getElementById("dz-area");
    if (!panel || !pick) return;
    const did = panel.dataset.disease;
    const fromUrl = new URLSearchParams(window.location.search).get("area");
    if (fromUrl && [...pick.options].some((o) => o.value === fromUrl)) {
      pick.value = fromUrl;
      if (fromUrl !== "US") show(fromUrl, did);
    }
    pick.addEventListener("change", () => {
      const url = new URL(window.location.href);
      if (pick.value === "US") url.searchParams.delete("area"); else url.searchParams.set("area", pick.value);
      history.replaceState(null, "", url);
      show(pick.value, did);
    });
  });
})();
