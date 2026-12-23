/* Endemicity · disease pages
 * The page arrives with the US chart drawn. Picking a state redraws the chart and the numbers from
 * data/areas/<state>.json, with the same geometry as the server-side drawing. Watchlist diseases
 * (data-kind="watch") draw weekly bars from the file's "watch" block instead of the baseline band.
 * Respiratory viruses (data-kind="resp") are drawn here for every area: weekly NHSN hospital admissions,
 * from the observed series in the forecast hub files. Forecasts themselves stay on Advanced.
 * They open on this season against the average and range of past seasons (share of ED visits, resp_seasons.json).
 * Where the page carries deaths by week (data-deaths, measles), a Cases/Deaths switch redraws the first chart;
 * deaths are US only, so the area picker is held at the US while deaths show.
 * Every weekly chart has a line that follows the finger, mouse or arrow keys, with that week's numbers under it.
 */
"use strict";

(function () {
  const NS = "http://www.w3.org/2000/svg";
  const STATUS = {
    above: ["Above baseline", "st-above"], below: ["Below baseline", "st-below"], normal: ["At baseline", ""],
    sparse: ["Too few to compare", ""], untracked: ["Too few for a baseline", ""], no_history: ["No baseline", ""], incomplete: ["Data missing", ""],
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
  // ---- the interactive line ----
  // svg: the chart; at(i): x of week i; n: weeks; text(i): the week's numbers; start: the week shown first.
  function scrub(svg, at, n, text, start, tip) {
    tip = tip || document.getElementById("dz-tip");
    if (!tip || n < 1) return;
    const vb = svg.viewBox.baseVal, step = n > 1 ? at(1) - at(0) : 1;
    const line = node("line", { class: "dz-scrub", y1: 16, y2: vb.height - 34 });
    let cur = -1;
    const go = (i) => {
      i = Math.max(0, Math.min(n - 1, i));
      if (i === cur) return;
      cur = i;
      line.setAttribute("x1", at(i).toFixed(1)); line.setAttribute("x2", at(i).toFixed(1));
      tip.textContent = text(i);
    };
    const move = (e) => {
      const r = svg.getBoundingClientRect();
      go(Math.round(((e.clientX - r.left) * vb.width / r.width - at(0)) / step));
    };
    svg.appendChild(line);
    svg.classList.add("dz-live");
    svg.setAttribute("tabindex", "0");
    svg.addEventListener("pointerdown", move);
    svg.addEventListener("pointermove", move);
    svg.addEventListener("keydown", (e) => {
      const to = { ArrowLeft: cur - 1, ArrowRight: cur + 1, Home: 0, End: n - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      go(to);
    });
    go(start);
  }
  // "Week 49, Dec 12": MMWR week 1 is the week ending on the first Saturday from Jan 4 on
  function weekName(year, week) {
    const d = new Date(Date.UTC(year, 0, 4));
    d.setUTCDate(4 + ((6 - d.getUTCDay() + 7) % 7) + 7 * (week - 1));
    return "Week " + week + ", " + d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  }
  const avgNum = (v) => (v < 10 ? String(Math.round(v * 10) / 10) : fmt(v));
  const count = (v, one, many) => fmt(v) + " " + (v === 1 ? one : many);

  function drawSeason(season, status, year, week) {
    const svg = chart(season, status), n = season.band_hi.length;
    document.getElementById("dz-chart").replaceChildren(svg);
    scrub(svg, (i) => LEFT + (i * W) / Math.max(n - 1, 1), n, (i) => {
      const out = [weekName(year, i + 1)], v = season.this_year[i];
      if (v !== null && v !== undefined) out.push(year + ": " + avgNum(v));
      if (season.median[i] !== null) out.push("median " + avgNum(season.median[i]));
      if (season.band_lo[i] !== null) out.push("range " + avgNum(season.band_lo[i]) + "–" + avgNum(season.band_hi[i]));
      return out.join(" · ");
    }, week - 1);
  }
  function drawBars(weekly, year, week, what, label) {
    const svg = bars(weekly, label), n = weekly.length;
    document.getElementById("dz-chart").replaceChildren(svg);
    scrub(svg, (i) => LEFT + ((i + 0.5) * W) / n, n, (i) => weekName(year, i + 1) + " · "
      + (i >= week ? "not reported yet" : weekly[i] === null ? "no report" : count(weekly[i], what, what + "s")), week - 1);
  }
  function noChart(text) {
    document.getElementById("dz-chart").replaceChildren(empty(text));
    const tip = document.getElementById("dz-tip");
    if (tip) tip.textContent = "";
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
  function bars(weekly, label) {
    const n = weekly.length, h = 200, bw = W / Math.max(n, 1);
    const top = niceMax(Math.max(1, ...weekly.filter((v) => v)));
    const y = (v) => 16 + h - (v / top) * h;
    const svg = node("svg", { class: "dz-chart", viewBox: `0 0 ${LEFT + W + 8} ${h + 50}`, role: "img", "aria-label": label || "Weekly cases this year" });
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
    if (w && weekly.some((v) => v)) drawBars(weekly, area.current[0], area.current[1], "case");
    else noChart("No weekly cases reported here this year.");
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

  // weekly admissions as bars over the last 26 weeks
  function respChart(observed) {
    observed = observed.slice(-26);
    const peak = Math.max(1, ...observed.map((o) => o[1]));
    const mag = Math.pow(10, Math.floor(Math.log10(peak)));
    const h = 200, top = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((k) => k * mag).find((v) => v >= peak);
    const LEFT = 84, W = 636;   // wider left margin: the tick labels are large on a phone
    const n = observed.length;
    const bw = W / Math.max(n, 1);
    const x = (i) => LEFT + i * bw;
    const y = (v) => 16 + h - (v / top) * h;
    const svg = node("svg", { class: "dz-chart", viewBox: `0 0 ${LEFT + W + 8} ${h + 50}`, role: "img",
      "aria-label": "Weekly hospital admissions, last 26 weeks" });
    for (const t of [0, top / 2, top]) {
      svg.appendChild(node("line", { class: "dz-grid", x1: LEFT, x2: LEFT + W, y1: y(t).toFixed(1), y2: y(t).toFixed(1) }));
      svg.appendChild(node("text", { class: "dz-tick", x: LEFT - 8, y: (y(t) + 4).toFixed(1), "text-anchor": "end" },
        t >= 1000 ? Math.round(t / 10) / 100 + "k" : String(Math.round(t * 100) / 100)));
    }
    observed.forEach((o, i) => {
      if (o[1]) svg.appendChild(node("rect", { class: "dz-bar", x: (x(i) + 1).toFixed(1), y: y(o[1]).toFixed(1),
        width: Math.max(bw - 2, 0.5).toFixed(1), height: (16 + h - y(o[1])).toFixed(1) }));
    });
    [[0, "start", x(0)], [n - 1, "end", x(n - 1) + bw]].forEach(([i, anchor, tx]) => {
      if (n) svg.appendChild(node("text", { class: "dz-tick", x: tx.toFixed(1), y: h + 40, "text-anchor": anchor }, shortDay(observed[i][0])));
    });
    scrub(svg, (i) => x(i) + bw / 2, n, (i) => "Week ending " + shortDay(observed[i][0]) + " · " + count(observed[i][1], "admission", "admissions"), n - 1);
    return svg;
  }

  // This season's share of ED visits against the average and range of past seasons
  const pct = (v) => (v === null || v === undefined ? "–" : (v < 0.995 ? v.toFixed(2) : v.toFixed(1)) + "%");
  function pastChart(d, a) {
    const n = a.avg.length, LEFT = 84, W = 636;
    const top = niceMax(Math.max(0.1, ...a.hi.concat(a.now).filter((v) => v !== null)));
    const x = (i) => LEFT + (i * W) / Math.max(n - 1, 1), y = (v) => 16 + H - (v / top) * H;
    const svg = node("svg", { class: "dz-chart", viewBox: `0 0 ${LEFT + W + 8} ${H + 50}`, role: "img",
      "aria-label": "Share of emergency department visits by week, this season against the average and range of past seasons" });
    for (const t of [0, top / 2, top]) {
      svg.appendChild(node("line", { class: "dz-grid", x1: LEFT, x2: LEFT + W, y1: y(t).toFixed(1), y2: y(t).toFixed(1) }));
      svg.appendChild(node("text", { class: "dz-tick", x: LEFT - 8, y: (y(t) + 4).toFixed(1), "text-anchor": "end" }, Math.round(t * 1000) / 1000 + "%"));
    }
    svg.appendChild(node("path", { class: "dz-band", d: band(a.lo, a.hi, x, y) }));
    svg.appendChild(node("path", { class: "dz-med", d: path(a.avg, x, y) }));
    svg.appendChild(node("path", { class: "dz-line now", d: path(a.now, x, y) }));
    let month = "", labels = 0;
    d.ends.slice(0, n).forEach((iso, i) => {   // every other month, at its first week
      const m = iso.slice(5, 7);
      if (m === month) return;
      month = m;
      if (labels++ % (n > 40 ? 3 : 2) === 0 && x(i) < LEFT + W - 40) svg.appendChild(node("text", { class: "dz-tick", x: x(i).toFixed(1), y: H + 40 },
        new Date(iso + "T12:00:00Z").toLocaleDateString("en-US", { month: "short", timeZone: "UTC" })));
    });
    const last = d.ends.indexOf(d.latest_week);
    scrub(svg, x, n, (i) => {
      const out = ["Week " + d.weeks[i] + ", " + shortDay(d.ends[i])];
      if (a.now[i] !== null) out.push("this season " + pct(a.now[i]));
      else if (i <= last) out.push("not reported");
      if (a.avg[i] !== null) out.push("average " + pct(a.avg[i]), "range " + pct(a.lo[i]).slice(0, -1) + "–" + pct(a.hi[i]));
      return out.join(" · ");
    }, last);
    return svg;
  }
  async function showSeasons(code, panel, stale) {
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    const d = await getJson("resp_seasons.json");
    if (stale()) return;
    const a = d && d.viruses[panel.dataset.disease] && d.viruses[panel.dataset.disease][code];
    set("dz-read", a ? a.read : "");
    if (!a) {
      noChart("No emergency department data for this area.");
      ["dz-s-last", "dz-s-avg", "dz-s-high", "dz-s-peaks"].forEach((id) => set(id, "–"));
      document.getElementById("dz-s-high").previousElementSibling.textContent = "High so far";
      return;
    }
    document.getElementById("dz-chart").replaceChildren(pastChart(d, a));
    set("dz-s-last", pct(a.latest));
    set("dz-s-avg", pct(a.avg[d.ends.indexOf(d.latest_week)]));
    set("dz-s-high", a.high ? pct(a.high[0]) : "–");
    set("dz-s-peaks", a.peaks ? pct(a.peaks[0]).slice(0, -1) + "–" + pct(a.peaks[1]) : "–");
    document.getElementById("dz-s-high").previousElementSibling.textContent = a.high ? "High so far, " + shortDay(a.high[1]) : "High so far";
  }

  async function showResp(code, panel, stale) {
    const box = document.getElementById("dz-chart");
    const set = (id, v) => { const n = document.getElementById(id); if (n) n.textContent = v; };
    const fc = await getJson(code === "US" ? "forecasts.json" : "forecasts_states.json");
    if (stale()) return;
    const hubId = panel.dataset.hub;
    const t = code === "US"
      ? fc && (fc.hubs.find((h) => h.id === hubId) || {}).targets.hosp
      : fc && fc.hubs[hubId] && fc.hubs[hubId].hosp && fc.hubs[hubId].hosp[code];
    const obs = ((t && t.observed) || []).slice(-26);
    if (!obs.length) {
      noChart("No hospital data for this area yet.");
      ["dz-last", "dz-chg", "dz-peak"].forEach((id) => set(id, "–"));
      return;
    }
    box.replaceChildren(respChart(obs));
    const last = obs[obs.length - 1][1], before = obs.length >= 4 ? obs[obs.length - 4][1] : null;
    set("dz-last", fmt(last));
    set("dz-chg", before ? (last >= before ? "Up " : "Down ") + Math.abs(Math.round(100 * (last - before) / before)) + "%" : "–");
    const top = obs.reduce((a, o) => (o[1] > a[1] ? o : a), obs[0]);
    set("dz-peak", fmt(top[1]));
    const k = document.getElementById("dz-peak") && document.getElementById("dz-peak").previousElementSibling;
    if (k) k.textContent = "Highest week, " + shortDay(top[0]);
  }

  // NCHS weekly deaths, last 26 weeks. The latest 3 weeks are drawn lighter: death certificates take weeks to
  // come in. A null week is one NCHS suppressed (1-9 deaths, states only), marked with a tick on the axis.
  function deathsChart(series) {
    const n = series.length, h = 200, LEFT = 84, W = 636, bw = W / Math.max(n, 1);
    const peak = Math.max(1, ...series.map((o) => o[1] || 0));
    const top = Math.max(10, niceMax(peak));
    const x = (i) => LEFT + i * bw, y = (v) => 16 + h - (v / top) * h;
    const svg = node("svg", { class: "dz-chart", viewBox: `0 0 ${LEFT + W + 8} ${h + 50}`, role: "img",
      "aria-label": "Weekly deaths, last 26 weeks" });
    for (const t of [0, top / 2, top]) {
      svg.appendChild(node("line", { class: "dz-grid", x1: LEFT, x2: LEFT + W, y1: y(t).toFixed(1), y2: y(t).toFixed(1) }));
      svg.appendChild(node("text", { class: "dz-tick", x: LEFT - 8, y: (y(t) + 4).toFixed(1), "text-anchor": "end" },
        t >= 1000 ? Math.round(t / 10) / 100 + "k" : String(Math.round(t * 100) / 100)));
    }
    series.forEach((o, i) => {
      const cls = "dz-bar" + (i >= n - 3 ? " dz-inc" : "");
      if (o[1] === null) svg.appendChild(node("rect", { class: "dz-sup", x: (x(i) + 1).toFixed(1), y: (16 + h - 3).toFixed(1),
        width: Math.max(bw - 2, 0.5).toFixed(1), height: 3 }));
      else if (o[1]) svg.appendChild(node("rect", { class: cls, x: (x(i) + 1).toFixed(1), y: y(o[1]).toFixed(1),
        width: Math.max(bw - 2, 0.5).toFixed(1), height: (16 + h - y(o[1])).toFixed(1) }));
    });
    [[0, "start", x(0)], [n - 1, "end", x(n - 1) + bw]].forEach(([i, anchor, tx]) => {
      if (n) svg.appendChild(node("text", { class: "dz-tick", x: tx.toFixed(1), y: h + 40, "text-anchor": anchor }, shortDay(series[i][0])));
    });
    scrub(svg, (i) => x(i) + bw / 2, n, (i) => "Week ending " + shortDay(series[i][0]) + " · "
      + (series[i][1] === null ? "1–9 deaths, hidden by NCHS" : count(series[i][1], "death", "deaths")) + (i >= n - 3 ? ", incomplete" : ""), n - 1);
    return svg;
  }
  async function showRespDeaths(code, panel, stale) {
    const box = document.getElementById("dz-chart");
    const set = (id, v) => { const n = document.getElementById(id); if (n) n.textContent = v; };
    const d = await getJson(panel.dataset.deathsFile);
    if (stale()) return;
    const series = (d && d.areas[code] && d.areas[code][panel.dataset.hub]) || [];
    if (!series.length) {
      noChart("No death data for this area.");
      set("dz-d-season", "–"); set("dz-d-peak", "–");
      return;
    }
    box.replaceChildren(deathsChart(series));
    const season = series.filter((o) => o[0] >= d.season_start);
    const known = season.filter((o) => o[1] !== null);
    set("dz-d-season", (known.length < season.length ? "≥ " : "") + fmt(known.reduce((a, o) => a + o[1], 0)));
    const withN = series.filter((o) => o[1] !== null);
    const top = withN.length ? withN.reduce((a, o) => (o[1] > a[1] ? o : a), withN[0]) : null;
    set("dz-d-peak", top ? fmt(top[1]) : "–");
    const k = document.getElementById("dz-d-peak").previousElementSibling;
    if (k) k.textContent = top ? "Highest week, " + shortDay(top[0]) : "Highest week";
  }

  let turn = 0;   // the latest request to draw; one that finishes after a newer one started draws nothing
  async function show(code, did, panel) {
    const mine = ++turn, stale = () => mine !== turn;
    if (panel.dataset.mode === "deaths") {
      if (panel.dataset.deathsFile) return showRespDeaths(code, panel, stale);
      return;   // measles: the deaths chart is US only and drawn by the switch
    }
    if (panel.dataset.mode === "seasons") return showSeasons(code, panel, stale);
    if (panel.dataset.kind === "resp") return showResp(code, panel, stale);
    try {
      const r = await fetch("/data/areas/" + encodeURIComponent(code) + ".json", { cache: "no-cache" });
      if (!r.ok) throw new Error(r.status);
      const area = await r.json();
      if (stale()) return;
      if (panel.dataset.kind === "watch") {
        if (!area.watch) throw new Error("no data");
        showWatch(area, did, panel);
        return;
      }
      const res = area.results[did], season = area.season[did];
      if (!res || !season) throw new Error("no data");
      drawSeason(season, res.status, area.current[0], area.current[1]);
      const [label, cls] = STATUS[res.status] || ["Can't compare", ""];
      const st = document.getElementById("dz-status");
      st.textContent = label; st.className = cls;
      document.getElementById("dz-last4").textContent = fmt(res.current);
      document.getElementById("dz-mean").textContent = fmt(res.mean);
      const ratio = document.getElementById("dz-ratio");
      ratio.textContent = res.ratio ? res.ratio.toFixed(1) + "×" : "–";
      ratio.className = "dz-stat-v " + cls;
    } catch (e) {
      if (stale()) return;
      noChart("No data for this area.");
      for (const id of ["dz-last4", "dz-mean", "dz-ratio", "dz-ytd", "dz-prev"]) {
        const n = document.getElementById(id);
        if (n) n.textContent = "–";
      }
    }
  }

  // Share buttons: data-share-url names the chart's own short page (it carries that chart's preview); without
  // one, the button shares this page as it stands, picked state included.
  async function share(btn) {
    const url = new URL(btn.dataset.shareUrl || window.location.href, window.location.origin).toString();
    const title = btn.dataset.shareTitle || document.title;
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

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("button.share").forEach((b) => b.addEventListener("click", () => share(b)));
    document.querySelectorAll("svg[data-tips]").forEach((svg) => {   // charts drawn by the build, such as wastewater
      const tips = JSON.parse(svg.dataset.tips), left = Number(svg.dataset.left), n = tips.length;
      const bw = (svg.viewBox.baseVal.width - 8 - left) / n;
      scrub(svg, (i) => left + (i + 0.5) * bw, n, (i) => tips[i], n - 1, svg.nextElementSibling);
    });
    const panel = document.getElementById("dz"), pick = document.getElementById("dz-area");
    if (!panel || !pick) return;
    const did = panel.dataset.disease;
    const [year, week] = (panel.dataset.week || "0-0").split("-").map(Number);
    const params = new URLSearchParams(window.location.search);
    const sw = document.getElementById("dz-measure");
    const modes = sw ? [...sw.querySelectorAll("button")].map((b) => b.dataset.m) : [];
    if (modes.length) panel.dataset.mode = modes[0];
    const fromUrl = params.get("area");
    if (fromUrl && [...pick.options].some((o) => o.value === fromUrl)) pick.value = fromUrl;
    // the US chart arrives drawn; draw it again from the page's own numbers to give it the interactive line
    if (pick.value === "US" && panel.dataset.season) drawSeason(JSON.parse(panel.dataset.season), panel.dataset.status, year, week);
    else if (pick.value === "US" && panel.dataset.weekly) {
      const weekly = JSON.parse(panel.dataset.weekly);
      if (weekly.length) drawBars(weekly, year, week, "case");
    } else show(pick.value, did, panel);
    if (sw) {
      const inline = panel.dataset.deaths ? JSON.parse(panel.dataset.deaths) : null;   // measles: US only, in the page
      const legend = document.getElementById("dz-legend"), casesLegend = legend.textContent;
      const URL_NAME = { cases: "admissions", deaths: "deaths" };   // ?show=, for a chart other than the first
      const setMeasure = (m) => {
        const dead = m === "deaths";
        sw.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.m === m)));
        panel.querySelectorAll("[data-show]").forEach((el) => { el.hidden = el.dataset.show !== m; });
        legend.hidden = m === "seasons";
        legend.textContent = dead ? panel.dataset.deathsLegend : casesLegend;
        panel.dataset.mode = m;
        const url = new URL(window.location.href);
        if (m === modes[0]) url.searchParams.delete("show"); else url.searchParams.set("show", URL_NAME[m]);
        if (inline) {
          pick.disabled = dead;
          if (dead && pick.value !== "US") { pick.value = "US"; url.searchParams.delete("area"); }
        }
        history.replaceState(null, "", url);
        if (dead && inline) {
          turn++;
          if (inline.some((v) => v)) drawBars(inline, year, week, "death", "Weekly deaths this year");
          else noChart("No deaths placed by week yet.");
        } else {
          show(pick.value, did, panel);
        }
      };
      sw.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => setMeasure(b.dataset.m)));
      const asked = modes.find((m, i) => i > 0 && URL_NAME[m] === params.get("show"));
      if (asked) setMeasure(asked);
    }
    pick.addEventListener("change", () => {
      const url = new URL(window.location.href);
      if (pick.value === "US") url.searchParams.delete("area"); else url.searchParams.set("area", pick.value);
      history.replaceState(null, "", url);
      show(pick.value, did, panel);
    });
  });
})();
