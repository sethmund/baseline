/* Endemicity · Baseline
 * Renders the JSON in data/ into the page. External text (feed headlines,
 * your content files) is only ever inserted as text nodes, never as HTML.
 */
"use strict";

(function () {
  const SVG = "http://www.w3.org/2000/svg";
  // data/ sits two folders above this script, so pages in subfolders (/news/) load the same files.
  const DATA = new URL("../../data/", (document.currentScript && document.currentScript.src) || window.location.href).href;
  const STATUS = {
    above: { text: "Above baseline", cls: "st-above" },
    below: { text: "Below baseline", cls: "st-below" },
    normal: { text: "At baseline", cls: "" },
    sparse: { text: "Too few to compare", cls: "" },
    untracked: { text: "Too few for a baseline", cls: "" },
    no_history: { text: "No baseline", cls: "" },
    incomplete: { text: "Data missing", cls: "" },
  };
  // Colors come from the stylesheet so charts follow light/dark mode.
  const cssVar = (name, fallback) => (getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback);
  const INK = cssVar("--ink", "#12201c"), BAND = cssVar("--band", "#dde6e2"), MED = cssVar("--median", "#7e8c87"),
    ABOVE = cssVar("--above-fill", "#b42a45"), BELOW = cssVar("--below", "#3a6a96");
  // On the dark header and In focus block, which stay dark in both modes: yellow is a count, rose is above, steel is below.
  const COUNT_DK = cssVar("--count-dk", "#f2c744"), ABOVE_DK = cssVar("--above-dk", "#f2788a"),
    BELOW_DK = cssVar("--below-dk", "#86aed6");

  // ---- helpers --------------------------------------------------------------
  function el(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k === "href") node.setAttribute("href", safeHref(v));
      else node.setAttribute(k, v === true ? "" : String(v));
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      node.appendChild(typeof kid === "string" ? document.createTextNode(kid) : kid);
    }
    return node;
  }
  function svg(tag, attrs) {
    const node = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, String(v));
    return node;
  }
  function safeHref(url) {
    try {
      const u = new URL(url, window.location.href);
      return u.protocol === "https:" || u.protocol === "http:" ? u.href : "#";
    } catch (e) {
      return "#";
    }
  }
  function external(url, attrs, ...kids) {
    return el("a", Object.assign({ href: url, rel: "noopener noreferrer", target: "_blank" }, attrs), ...kids);
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function $(id) { return document.getElementById(id); }
  async function load(name) {
    try {
      const r = await fetch(DATA + name, { cache: "no-cache" });
      return r.ok ? await r.json() : null;
    } catch (e) {
      return null;
    }
  }
  function fmtDate(iso) {
    if (!iso) return "";
    const d = new Date(iso.length === 10 ? iso + "T12:00:00Z" : iso);
    if (isNaN(d)) return "";
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
  }
  function fmtNum(n) { return n === null || n === undefined ? "–" : Number(n).toLocaleString("en-US"); }
  function ratioText(r) {
    if (r === null || r === undefined) return "–";
    return (r >= 10 ? r.toFixed(0) : r.toFixed(1)) + "×";
  }
  function inkFor(status) { return status === "above" ? ABOVE : status === "below" ? BELOW : INK; }
  function empty(text) { return el("p", { class: "empty", text: text }); }

  // ---- state ------------------------------------------------------------------
  let summary = null;
  let areaCache = {};

  function areaFromUrl(areas) {
    const code = new URLSearchParams(window.location.search).get("area");
    return areas.some((a) => a.id === code) ? code : "US";
  }

  // ---- the baseline -----------------------------------------------------------
  function renderHeadline(code) {
    const res = summary.results[code] || {};
    const vals = Object.values(res);
    const above = vals.filter((r) => r.status === "above").length;
    const assessable = vals.filter((r) => ["normal", "above", "below"].includes(r.status)).length;
    const name = summary.areas.find((a) => a.id === code).name;
    const where = code === "US" ? "" : "In " + name + ", ";
    $("headline").textContent = where + (above ? above + " of " + assessable : (where ? "no" : "No")) +
      (above === 1 ? " disease is" : " diseases are") + " above baseline this week.";
  }

  function line(values, x, y) {
    let d = "", pen = false;
    values.forEach((v, i) => {
      if (v === null || v === undefined) { pen = false; return; }
      d += (pen ? " L" : " M") + x(i).toFixed(1) + "," + y(v).toFixed(1);
      pen = true;
    });
    return d.trim();
  }

  function band(lo, hi, x, y) {
    // one closed polygon per unbroken run of weeks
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

  // Each card links to its disease page; CSS stretches the name's link over the whole card.
  function diseaseHref(id, code) {
    return "/disease/" + encodeURIComponent(id) + "/" + (code && code !== "US" ? "?area=" + encodeURIComponent(code) : "");
  }

  function panel(disease, result, season, code) {
    const st = STATUS[result.status] || STATUS.incomplete;
    const all = [].concat(season.band_hi, season.this_year).filter((v) => v !== null);
    const max = Math.max(1, ...all) * 1.08;
    const n = season.band_hi.length;
    const x = (i) => (i / Math.max(n - 1, 1)) * 260;
    const y = (v) => 76 - (v / max) * 70;
    const chart = svg("svg", { viewBox: "0 0 260 80", preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false" });
    chart.appendChild(svg("path", { d: band(season.band_lo, season.band_hi, x, y), fill: BAND }));
    chart.appendChild(svg("path", { d: line(season.median, x, y), fill: "none", stroke: MED, "stroke-width": 1.2,
      "stroke-dasharray": "3 3", "vector-effect": "non-scaling-stroke" }));
    chart.appendChild(svg("path", { d: line(season.this_year, x, y), fill: "none", stroke: inkFor(result.status),
      "stroke-width": 2.4, "vector-effect": "non-scaling-stroke" }));
    const label = disease.name + ": " + ratioText(result.ratio) + " of baseline. " + st.text + ".";
    return el("article", { class: "panel", "aria-label": label },
      el("div", { class: "panel-top" },
        el("a", { class: "panel-name", href: diseaseHref(disease.id, code), title: disease.name },
          el("span", { class: "panel-name-t", text: disease.name })),
        el("span", { class: "panel-ratio " + st.cls, text: ratioText(result.ratio) })),
      chart,
      el("div", { class: "panel-foot" },
        el("span", { text: "Jan" }),
        el("span", { class: "st-flag " + st.cls, text: (result.few ? st.text + " · few cases" : st.text).toUpperCase() }),
        el("span", { text: "Dec" })),
      result.driver ? el("span", { class: "panel-driver",
        text: "Mostly " + result.driver.name + " (" + fmtNum(result.driver.current) + " of " + fmtNum(result.current) + ")" }) : null);
  }

  function order(code) {
    const res = summary.results[code] || {};
    return summary.diseases
      .filter((d) => res[d.id])
      .sort((a, b) => {
        // flagged diseases first, then by distance from 1x, then the ones we can't assess
        const rank = (r) => (r.status === "above" || r.status === "below" ? 2 : r.ratio ? 1 : 0);
        const dist = (r) => (r.ratio ? Math.abs(Math.log(r.ratio)) : 0);
        const ra = res[a.id], rb = res[b.id];
        return rank(rb) - rank(ra) || dist(rb) - dist(ra);
      });
  }

  // Diseases whose ratio moved most since last week (same revised data, window one week earlier).
  function renderMovers(code) {
    if (!$("mover-list")) return;
    const res = summary.results[code] || {};
    const ok = (s) => ["normal", "above", "below"].includes(s);
    const names = Object.fromEntries(summary.diseases.map((d) => [d.id, d.name]));
    const list = Object.entries(res)
      .filter(([, r]) => r.ratio > 0 && r.prev_ratio > 0 && (ok(r.status) || ok(r.prev_status)))
      .map(([id, r]) => ({ id, r, score: Math.abs(Math.log(r.ratio / r.prev_ratio)),
        crossed: r.status !== r.prev_status && (ok(r.status) || ok(r.prev_status)) }))
      .filter((m) => m.crossed || m.score >= 0.03)
      .sort((a, b) => b.crossed - a.crossed || b.score - a.score)
      .slice(0, 4);
    const box = $("mover-list");
    clear(box);
    $("movers").hidden = !list.length;
    for (const m of list) {
      const r = m.r, up = r.ratio > r.prev_ratio;
      const st = STATUS[r.status] || { text: "", cls: "" };
      const pct = Math.round(Math.abs(r.ratio / r.prev_ratio - 1) * 100);
      const change = m.crossed && ok(r.status) ? "Now " + st.text.toLowerCase() : (up ? "Up " : "Down ") + pct + "%";
      box.appendChild(el("li", { class: "mover" },
        el("a", { class: "mover-name", href: diseaseHref(m.id, code), text: names[m.id] || m.id }),
        el("span", { class: "mover-ratio" }, r.prev_ratio.toFixed(2) + "× → ",
          el("span", { class: st.cls, text: r.ratio.toFixed(2) + "×" }), up ? " ▲" : " ▼"),
        el("span", { class: "mover-change", text: change })));
    }
  }

  async function renderArea(code) {
    renderHeadline(code);
    renderMovers(code);
    const box = $("panels");
    if (!box) return;   // the home page: headline and movers only
    $("csv-link").setAttribute("href", "/data/csv/" + code + ".csv");
    if (!areaCache[code]) areaCache[code] = await load("areas/" + code + ".json");
    const data = areaCache[code];
    clear(box);
    if (!data) { box.appendChild(empty("No weekly series for this area yet.")); return; }
    const ordered = order(code).filter((d) => data.season[d.id]);
    const st = (d) => data.results[d.id].status;
    const sections = [
      { name: "Above baseline", items: ordered.filter((d) => st(d) === "above") },
      { name: "Below baseline", items: ordered.filter((d) => st(d) === "below") },
      { name: "At baseline", items: ordered.filter((d) => st(d) === "normal") },
      { name: "Too few cases for a baseline", items: ordered.filter((d) => st(d) === "untracked") },
      { name: "Can't compare", items: ordered.filter((d) => !["above", "below", "normal", "untracked"].includes(st(d))) },
    ];
    for (const sec of sections) {
      if (!sec.items.length) continue;
      const grid = el("div", { class: "panels" });
      sec.items.forEach((d) => grid.appendChild(panel(d, data.results[d.id], data.season[d.id], code)));
      box.appendChild(el("div", { class: "panel-group" },
        el("h3", { class: "panel-group-title", text: sec.name + " · " + sec.items.length }), grid));
    }
  }

  function setupBaseline() {
    const cur = summary.current;
    $("strip-week").textContent = "MMWR week " + cur.week + " · ending " + fmtDate(cur.week_ending);
    $("strip-updated").textContent = "Updated " + fmtDate(summary.generated);
    $("sample-banner").hidden = !summary.sample;
    const select = $("area-select");
    if (!select) { renderArea("US"); return; }   // the home page: US headline and movers
    $("legend-year").textContent = cur.year + ", 3-week average";
    const yrs = summary.baseline_years;
    $("legend-band").textContent = "Range, " + yrs[0] + "–" + yrs[yrs.length - 1];
    for (const a of summary.areas) select.appendChild(el("option", { value: a.id, text: a.name }));
    const start = areaFromUrl(summary.areas);
    select.value = start;
    select.addEventListener("change", () => {
      const url = new URL(window.location.href);
      if (select.value === "US") url.searchParams.delete("area"); else url.searchParams.set("area", select.value);
      window.history.replaceState(null, "", url);
      renderArea(select.value);
    });
    renderArea(start);
  }

  // ---- note ------------------------------------------------------------------
  function renderNote(note) {
    const box = $("note-body");
    if (!box) return;
    clear(box);
    const paras = (note && note.paragraphs) || [];
    if (!paras.length) { box.appendChild(el("p", { text: "No note this week." })); return; }
    paras.forEach((p) => box.appendChild(el("p", { text: p })));
  }

  // ---- rare in the US (from the NNDSS summary) -------------------------------------
  function weeklyBars(values, color, height) {
    const vals = values.map((v) => (v === null || v === undefined ? 0 : v));
    const last = values.reduce((acc, v, i) => (v === null || v === undefined ? acc : i), -1);
    const max = Math.max(1, ...vals);
    const n = values.length, w = 260 / n;
    const chart = svg("svg", { viewBox: "0 0 260 " + height, preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false" });
    chart.appendChild(svg("rect", { x: 0, y: height - 1, width: 260, height: 1, fill: cssVar("--dark-rule", "#26342f") }));
    vals.forEach((v, i) => {
      if (i > last || v <= 0) return;
      const h = Math.max(1.5, (v / max) * (height - 2));
      chart.appendChild(svg("rect", { x: (i * w).toFixed(2), y: (height - h).toFixed(2), width: Math.max(w - 1, 1).toFixed(2), height: h.toFixed(2), fill: color }));
    });
    return chart;
  }

  // Month labels under a year of weekly bars (MMWR weeks of the current year), every other month.
  function weekAxis(n) {
    const cur = summary.current, end = new Date(cur.week_ending + "T12:00:00Z");
    const axis = el("div", { class: "bar-axis", "aria-hidden": "true" });
    let prevMonth = -1;
    for (let i = 0; i < n; i++) {
      const d = new Date(end.getTime() - 7 * 86400000 * (cur.week - (i + 1)));
      const m = d.getUTCMonth();
      if (m !== prevMonth && m % 2 === 0 && d.getUTCFullYear() === cur.year && i < n - 3) {
        const tick = el("span", { text: d.toLocaleDateString("en-US", { month: "short", timeZone: "UTC" }) });
        tick.style.left = (100 * i / n).toFixed(2) + "%";
        axis.appendChild(tick);
      }
      prevMonth = m;
    }
    return axis;
  }

  // Labeled bars: [{name, value, note, hot, href}], scaled to the largest value. SVG widths, since the page's CSP
  // allows no inline styles.
  function barRows(rows) {
    const max = Math.max(1, ...rows.map((r) => r.value || 0));
    return el("div", { class: "tile-rows" }, ...rows.map((r) => {
      const bar = svg("svg", { viewBox: "0 0 100 8", preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false" });
      bar.appendChild(svg("rect", { x: 0, y: 0, width: Math.max(0.8, ((r.value || 0) / max) * 100).toFixed(1), height: 8,
        fill: r.hot ? COUNT_DK : cssVar("--on-dark-3", "#94a6a0") }));
      return el("div", { class: "tile-row" },
        r.href ? el("a", { class: "tile-row-n", href: r.href, text: r.name }) : el("span", { class: "tile-row-n", text: r.name }),
        el("span", { class: "tile-row-bar" }, bar),
        el("span", { class: "tile-row-v", text: fmtNum(r.value) }),
        el("span", { class: "tile-row-note" }, r.note || "", r.noteMore ? el("span", { class: "tile-row-more", text: r.noteMore }) : null));
    }));
  }

  // A baseline panel in miniature for the dark In focus block.
  function darkSeason(season, status) {
    const all = [].concat(season.band_hi, season.this_year).filter((v) => v !== null);
    const max = Math.max(1, ...all) * 1.08;
    const n = season.band_hi.length;
    const x = (i) => (i / Math.max(n - 1, 1)) * 260;
    const y = (v) => 54 - (v / max) * 50;
    const chart = svg("svg", { class: "tile-season", viewBox: "0 0 260 56", preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false" });
    chart.appendChild(svg("path", { d: band(season.band_lo, season.band_hi, x, y), fill: cssVar("--dark-band", "#1c2a28") }));
    chart.appendChild(svg("path", { d: line(season.median, x, y), fill: "none", stroke: cssVar("--on-dark-3", "#94a6a0"),
      "stroke-width": 1.2, "stroke-dasharray": "3 3", "vector-effect": "non-scaling-stroke" }));
    chart.appendChild(svg("path", { d: line(season.this_year, x, y), fill: "none",
      stroke: status === "above" ? ABOVE_DK : status === "below" ? BELOW_DK : cssVar("--on-dark", "#e4eeeb"),
      "stroke-width": 2.2, "vector-effect": "non-scaling-stroke" }));
    return chart;
  }

  const more = () => el("span", { class: "tile-more", text: "Details →" });

  // Baseline diseases kept in In focus whatever their status, with the states running above their own baseline.
  const PINNED = [];   // baseline diseases to show as In focus cards (hepatitis B now sits in the Watchlist table)
  function pinnedTile(id) {
    const us = (summary.results.US || {})[id];
    const d = summary.diseases.find((x) => x.id === id);
    if (!us || !d) return null;
    const above = us.status === "above";
    const states = summary.areas
      .filter((a) => a.id !== "US")
      .map((a) => ({ id: a.id, name: a.name, r: (summary.results[a.id] || {})[id] }))
      .filter((x) => x.r && x.r.status === "above" && x.r.current >= 5)
      .sort((a, b) => b.r.current - a.r.current);
    const season = areaCache.US && areaCache.US.season[id];
    return el("article", { class: "tile tile-off tile-surge",
        "aria-label": d.name + ": " + fmtNum(us.current) + " cases in the last 4 weeks, " + ratioText(us.ratio) + " baseline" },
      el("a", { class: "tile-name", href: diseaseHref(d.id), text: d.name }),
      el("span", { class: "tile-num", text: fmtNum(us.current) }),
      el("span", { class: "tile-ratio" + (above ? "" : " calm"), text: ratioText(us.ratio) + " baseline" }),
      el("span", { class: "tile-vs", text: "in the last 4 weeks · " + fmtNum(Math.round(us.mean)) + " usual for this time of year" }),
      season ? darkSeason(season, us.status) : null,
      states.length
        ? el("div", { class: "tile-sub" }, el("span", { class: "tile-news-k", text: "Above baseline" }),
            barRows(states.slice(0, 4).map((x) => ({ name: x.name, value: x.r.current, note: ratioText(x.r.ratio), hot: true, href: diseaseHref(id, x.id) }))))
        : el("span", { class: "tile-where", text: "No single state stands out" }),
      more());
  }

  // Respiratory viruses, from the forecast hubs, wastewater and Rt rather than NNDSS. One compact card each,
  // shown while that virus is active: national wastewater at Moderate or above, or hospital admissions up
  // more than 10% over 3 weeks.
  let resp = {};
  let deaths = {};   // deaths.json: measles (CDC), COVID-19 and flu this season (NCHS), children with flu (FluView)
  // "22 deaths this year" under a card's count, where a source has deaths for it
  const deathLine = (text) => el("span", { class: "tile-deaths" },
    el("b", { text: text.split(" ")[0] }), " " + text.split(" ").slice(1).join(" "));
  function respDeaths(hub) {
    const r = deaths.resp;
    if (!r || !(hub in r) || (hub !== "covid" && hub !== "flu")) return null;
    const kids = hub === "flu" && deaths.flu_peds ? " · " + fmtNum(deaths.flu_peds.deaths) + " in children (FluView)" : "";
    return deathLine(fmtNum(r[hub]) + " deaths since " + shortDate(r.since) + " · NCHS provisional" + kids);
  }
  const shortDate = (iso) => fmtDate(iso).replace(/, \d{4}$/, "");
  const RESP = [
    { hub: "covid", name: "COVID-19", ww: "SARS-CoV-2", rt: "COVID-19", href: "/disease/covid/" },
    { hub: "flu", name: "Influenza", ww: "Influenza A virus", rt: "Influenza", href: "/disease/flu/" },
    { hub: "rsv", name: "RSV", ww: "RSV", rt: "RSV", href: "/disease/rsv/" },
  ];
  function respTile(v) {
    const hub = ((resp.fc && resp.fc.hubs) || []).find((h) => h.id === v.hub);
    const obs = hub && hub.targets.hosp && hub.targets.hosp.observed;
    if (!obs || obs.length < 4) return null;
    const [lastDate, last] = obs[obs.length - 1], before = obs[obs.length - 4][1];
    const chg = before ? Math.round(100 * (last - before) / before) : null;
    const wwP = ((resp.ww && resp.ww.pathogens) || []).find((p) => p.id === v.ww);
    const level = wwP && wwP.national_level;
    if (!(["Moderate", "High", "Very High"].includes(level) || (chg !== null && chg > 10))) return null;
    const est = ((resp.rt && resp.rt.estimates) || []).filter((e) => e.disease === v.rt);
    const usRt = est.find((e) => e.area === "US");
    const states = est.filter((e) => e.area !== "US");
    const growing = states.filter((e) => /growing/i.test(e.category)).length;
    const fc = hub.targets.hosp.ensemble || [];
    const end = fc.length ? fc[fc.length - 1] : null;
    const facts = [level ? "Wastewater " + level.toLowerCase() : null,
      usRt ? "Rt " + usRt.median.toFixed(2) : null,
      states.length ? "growing in " + growing + " of " + states.length + " states" : null].filter(Boolean).join(" · ");
    return el("article", { class: "tile tile-off tile-surge",
        "aria-label": v.name + ": " + fmtNum(last) + " hospital admissions in the week ending " + fmtDate(lastDate) },
      el("a", { class: "tile-name", href: v.href, text: v.name }),
      el("span", { class: "tile-num", text: fmtNum(last) }),
      chg !== null ? el("span", { class: "tile-ratio" + (chg > 0 ? "" : " calm"), text: (chg >= 0 ? "up " : "down ") + Math.abs(chg) + "% in 3 weeks" }) : null,
      el("span", { class: "tile-vs", text: "hospital admissions, week ending " + shortDate(lastDate) +
        (end && end.q50 ? " · forecast " + fmtNum(Math.round(end.q50)) + " by " + shortDate(end.date) : "") }),
      respDeaths(v.hub),
      weeklyBars(obs.slice(-26).map((o) => o[1]), COUNT_DK, 36),
      facts ? el("span", { class: "tile-where", text: facts }) : null,
      more());
  }

  // Seasonal diseases (focus_months: [first, last] in config/baseline.json) get state surge cards only in
  // season. Year-to-date totals stay high after a season ends, and late reporting hides the end in weekly counts.
  function inSeason(w) {
    if (!w.focus_months) return true;
    const m = new Date().getMonth() + 1;   // today's month, not the data's: CDC's week runs a week or two behind
    const [a, b] = w.focus_months;
    return a <= b ? m >= a && m <= b : m >= a || m <= b;
  }

  // Watchlist diseases. The In focus cards get diseases running far above last year nationally and states
  // running far above their own last year. The Watchlist table under the baseline panels holds the other
  // high-consequence diseases (and hepatitis B, marked table_only), high-consequence first; the rest are on the disease index.
  function renderWatch() {
    const body = $("wl-body"), zero = $("watch-zero"), cards = $("offchart-cards");
    clear(body);
    for (const old of cards.querySelectorAll(".tile-off")) old.remove();
    const list = (summary && summary.watchlist) || [];
    const prevYear = summary ? summary.current.year - 1 : "";
    const since = (n) => fmtNum(n) + " by this week of " + prevYear;
    const tile = (w, size) => {
      const big = size === "big", nStates = big ? 5 : 2;
      const where = w.states.slice(0, nStates).map((s) => s.name + " " + fmtNum(s.ytd)).join(" · ");
      const more = w.n_states - Math.min(w.states.length, nStates);
      const weekly = !w.late_weekly;   // mosquito-borne counts arrive weeks late, so recent weeks would mislead
      return el("article", { class: "tile" + (big ? " tile-lead tile-off" : ""),
        "aria-label": w.name + ": " + fmtNum(w.ytd) + " cases this year, " + since(w.prev_ytd) },
        el("a", { class: "tile-name", href: diseaseHref(w.id), text: w.name }),
        el("span", { class: "tile-num", text: fmtNum(w.ytd) }),
        big && w.ratio ? el("span", { class: "tile-ratio", text: w.ratio + "× last year" }) : null,
        el("span", { class: "tile-vs", text: since(w.prev_ytd) }),
        weekly ? el("span", { class: "tile-vs", text: fmtNum(w.last4) + " in the last 4 weeks" }) : null,
        weekly ? weeklyBars(w.weekly, big ? COUNT_DK : cssVar("--on-dark-2", "#c3d2cd"), big ? 64 : 36) : null,
        weekly && big ? weekAxis(w.weekly.length) : null,
        // under the case lines and their chart, so the 4-week line doesn't read as a count of deaths
        deaths[w.id] && deaths[w.id].year === summary.current.year
          ? deathLine(fmtNum(deaths[w.id].deaths) + (deaths[w.id].deaths === 1 ? " death" : " deaths") + " this year · " + (deaths[w.id].source || "CDC")) : null,
        big ? leadStates(w) : where ? el("span", { class: "tile-where", text: where + (more > 0 ? " · +" + more + " more" : "") }) : null,
        big ? el("span", { class: "tile-more", text: "Details →" }) : null);
    };
    // The lead card's states: this year's top states, with how far each is above its own last year.
    const leadStates = (w) => {
      const surge = Object.fromEntries((w.state_surges || []).map((s) => [s.id, s]));
      const top = w.states.slice(0, 5);
      const rest = w.n_states - top.length;
      return el("div", { class: "tile-sub" },
        el("span", { class: "tile-news-k", text: "Most cases this year · × last year" }),
        barRows(top.map((s) => ({ name: s.name, value: s.ytd, hot: !!surge[s.id], href: diseaseHref(w.id, s.id),
          note: surge[s.id] ? fmtNum(Math.round(surge[s.id].ratio)) + "×" : "", noteMore: surge[s.id] ? " last year" : "" }))),
        rest > 0 ? el("span", { class: "tile-where", text: "+" + rest + " more states" }) : null);
    };
    const surgeTile = (w, st) => el("article", { class: "tile tile-off tile-surge",
        "aria-label": w.name + " in " + st.name + ": " + fmtNum(st.ytd) + " cases this year, " + since(st.prev_ytd) },
      el("a", { class: "tile-name", href: diseaseHref(w.id, st.id), text: w.name + " · " + st.name }),
      el("span", { class: "tile-num", text: fmtNum(st.ytd) }),
      el("span", { class: "tile-ratio", text: st.ratio ? st.ratio + "× last year" : "none by this week last year" }),
      el("span", { class: "tile-vs", text: "cases this year, against the same week last year" }),
      barRows([{ name: String(summary.current.year), value: st.ytd, hot: true },
               { name: String(prevYear), value: st.prev_ytd }]),
      el("span", { class: "tile-where", text: "US total " + fmtNum(w.ytd) + " · " + since(w.prev_ytd) }),
      w.late_weekly ? el("span", { class: "tile-where", text: "Reported weeks late; recent weeks will fill in" }) : null,
      more());

    const off = list.filter((w) => w.ytd && w.off_chart);
    const surging = list.filter((w) => w.ytd && !w.off_chart && (w.state_surges || []).length && inSeason(w));
    for (const w of off) cards.appendChild(tile(w, "big"));
    // state surges sit in a column beside the lead tile; the respiratory cards follow, then pinned diseases last
    const side = el("div", { class: "tile-stack" });
    for (const w of surging) for (const st of w.state_surges) side.appendChild(surgeTile(w, st));
    for (const old of cards.querySelectorAll(".tile-stack")) old.remove();
    if (side.children.length) cards.appendChild(side);
    const respRow = $("resp-cards");
    clear(respRow);
    for (const v of RESP) { const t = respTile(v); if (t) respRow.appendChild(t); }
    for (const id of PINNED) { const t = pinnedTile(id); if (t) respRow.appendChild(t); }
    respRow.hidden = !respRow.children.length;
    cards.hidden = !(off.length || side.children.length);

    // the table keeps high-priority diseases (and any marked table_only); every other one is on the disease index
    const leads = new Set([...off, ...surging].map((w) => w.id));
    const kept = list.filter((w) => w.high_consequence || w.table_only);
    const rows = kept.filter((w) => w.ytd && !leads.has(w.id))
      .sort((a, b) => (b.high_consequence ? 1 : 0) - (a.high_consequence ? 1 : 0) || b.ytd - a.ytd);
    for (const w of rows) body.appendChild(watchRow(w));
    const none = kept.filter((w) => !w.ytd);
    zero.textContent = none.length ? "No US cases this year: " + none.map((w) => w.name).join(", ") + "." : "";
    $("wl-year").textContent = summary.current.year;
    $("wl-prev").textContent = prevYear;
    $("watchlist").hidden = !(rows.length || none.length);
    $("offchart").hidden = !(off.length || side.children.length || respRow.children.length);
  }

  // One watchlist table row. Mosquito-borne counts arrive weeks late, so they get no recent-weeks figures.
  function watchRow(w) {
    const weekly = !w.late_weekly;
    const where = w.states.slice(0, 3).map((s) => s.name + " " + fmtNum(s.ytd)).join(" · ");
    const more = w.n_states - Math.min(w.states.length, 3);
    const up = w.prev_ytd ? w.ytd > w.prev_ytd : w.ytd > 0;
    return el("tr", { class: w.high_consequence ? "wl-hc" : null },
      el("th", { scope: "row", class: "wl-name" },
        w.high_consequence ? el("span", { class: "wl-mark", title: "High priority" },
          el("span", { class: "visually-hidden", text: "High priority: " })) : null,
        el("a", { class: "wl-link", href: diseaseHref(w.id), text: w.name })),
      el("td", { class: "num wl-ytd" + (up ? " wl-up" : "") }, fmtNum(w.ytd)),
      el("td", { class: "num wl-prev", "data-label": "last year" }, fmtNum(w.prev_ytd)),
      el("td", { class: "num wl-4w" + (weekly ? "" : " wl-na"), "data-label": "last 4 wks" }, weekly ? fmtNum(w.last4) : "–"),
      el("td", { class: "wl-spark" }, weekly ? weeklyBars(w.weekly, w.high_consequence ? COUNT_DK : cssVar("--on-dark-2", "#c3d2cd"), 22) : null),
      el("td", { class: "wl-where" }, where + (more > 0 ? " · +" + more : "")));
  }

  // ---- news (data/news.json, ranked by the news pipeline) -------------------------
  const TIER_LABEL = { agency: "Official", trade: "Specialty", wire: "Wire", national: "National", local: "Local", other: "Web" };
  const inKind = (s, kind) => (kind === "policy") === (s.topic === "policy");
  // A story placed outside the US gets "Global" instead of its outlet tier, so an Indian
  // paper's story doesn't read as US local news. Official (WHO, CDC) keeps its label.
  function isAbroad(loc) {
    if (!loc || !summary) return false;
    if (loc.endsWith(" County") || loc === "New York City" || loc === "United States") return false;
    return !summary.areas.some((a) => a.name === loc);
  }
  function tierTag(s) {
    if (s.tier !== "agency" && isAbroad(s.location)) return el("span", { class: "tag tag-global", text: "Global" });
    return el("span", { class: "tag tag-" + (s.tier === "agency" ? "official" : "news"), text: TIER_LABEL[s.tier] || s.tier });
  }
  const NEWS_SHOWN = 14;
  const NEWS_SHOWN_PHONE = 8;
  const isPhone = () => window.matchMedia("(max-width: 640px)").matches;
  const isNewsPage = () => document.body.dataset.page === "news";

  function renderNews(data, kind, all) {
    const box = $("news-list");
    clear(box);
    const matching = (Array.isArray(data) ? data : []).filter((s) => inKind(s, kind));
    const items = isNewsPage() ? matching : matching.slice(0, all || !isPhone() ? NEWS_SHOWN : NEWS_SHOWN_PHONE);
    const more = $("news-more");
    if (more) {
      more.hidden = items.length >= Math.min(matching.length, NEWS_SHOWN);
      more.onclick = () => renderNews(data, kind, true);
    }
    if (!items.length) { box.appendChild(empty("No news right now.")); return; }
    for (const s of items) {
      const meta = [s.pathogens.join(", "), s.location, fmtDate(s.published_at)].filter(Boolean).join(" · ");
      box.appendChild(external(s.url, { class: "item" },
        el("span", { class: "item-meta" },
          tierTag(s),
          s.is_novel ? el("span", { class: "tag tag-new", text: "New" }) : null,
          el("span", { text: meta })),
        el("span", { class: "item-title", text: s.title }),
        s.ref ? el("span", { class: "item-ref", text: s.ref }) : null,
        el("span", { class: "item-src", text: (s.outlet || s.domain) + (s.related ? " · +" + s.related + " related" : "") })));
    }
  }

  // On /news/, ?topic=politics opens the Politics tab, so either tab can be shared as a link.
  function setupNews(data) {
    const buttons = document.querySelectorAll("#news-filters button");
    const pick = (kind) => buttons.forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.kind === kind)));
    buttons.forEach((b) => b.addEventListener("click", () => {
      pick(b.dataset.kind);
      if (isNewsPage()) {
        const url = new URL(window.location.href);
        if (b.dataset.kind === "policy") url.searchParams.set("topic", "politics"); else url.searchParams.delete("topic");
        window.history.replaceState(null, "", url);
      }
      renderNews(data, b.dataset.kind);
    }));
    const start = isNewsPage() && new URLSearchParams(window.location.search).get("topic") === "politics" ? "policy" : "outbreaks";
    pick(start);
    renderNews(data, start);
  }

  // ---- subscribe ---------------------------------------------------------


  function renderSite(site) {
    if (!site) return;

    const sub = site.subscribe || {};
    if (sub.form_action) {
      const form = el("form", { method: "post", action: sub.form_action, target: "_blank" },
        el("label", {}, "Email", el("input", { type: "email", name: sub.field || "email", required: true,
          autocomplete: "email", placeholder: "you@example.org" })),
        el("button", { type: "submit", text: "Subscribe" }));
      form.style.display = "contents";
      $("subscribe-actions").prepend(form);
    }
  }

  // ---- boot --------------------------------------------------------------------
  async function main() {
    if (isNewsPage()) {   // the news-only page: no baseline panels, just the ranked list
      const [site, base, newsItems] = await Promise.all(["site.json", "baseline.json", "news.json"].map(load));
      renderSite(site);
      if (base) summary = base;   // area names tell US stories from abroad
      setupNews(newsItems);
      return;
    }
    const [site, base, note, newsItems, usArea, fc, rt, ww, dead] = await Promise.all(
      ["site.json", "baseline.json", "note.json", "news.json", "areas/US.json",
       "forecasts.json", "rt.json", "wastewater.json", "deaths.json"].map(load));
    resp = { fc, rt, ww };
    deaths = dead || {};
    if (usArea) areaCache.US = usArea;
    renderSite(site);
    renderNote(note);
    if (base) summary = base;   // news uses the area names to tell US from abroad
    if ($("news-list")) setupNews(newsItems);
    if (base) {
      summary = base;
      setupBaseline();
      if ($("watchlist")) renderWatch();
    } else {
      $("headline").textContent = "No baseline data yet.";
      $("strip-week").textContent = "Run the pipeline to load CDC data.";
    }
  }

  document.addEventListener("DOMContentLoaded", main);
})();
