/* Endemicity · Baseline
 * Renders the JSON in data/ into the page. External text (feed headlines,
 * your content files) is only ever inserted as text nodes, never as HTML.
 */
"use strict";

(function () {
  const SVG = "http://www.w3.org/2000/svg";
  const STATUS = {
    above: { text: "Above baseline", cls: "st-above" },
    below: { text: "Below baseline", cls: "st-below" },
    normal: { text: "At baseline", cls: "" },
    sparse: { text: "Too few to compare", cls: "" },
    no_history: { text: "No baseline", cls: "" },
    incomplete: { text: "Data missing", cls: "" },
  };
  const INK = "#0e0e0e", BAND = "#dddad0", MED = "#6e6b62", ABOVE = "#e2551f", BELOW = "#1e4fb8", GREY = "#8c897f";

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
      const r = await fetch("data/" + name, { cache: "no-cache" });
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
  function axisPos(r) { return Math.max(0, Math.min(100, 50 + 25 * Math.log2(Math.max(r, 1e-6)))); }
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

  function panel(disease, result, season) {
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
        el("span", { class: "panel-name", text: disease.name, title: disease.name }),
        el("span", { class: "panel-ratio " + st.cls, text: ratioText(result.ratio) })),
      chart,
      el("div", { class: "panel-foot" },
        el("span", { text: "Jan" }),
        el("span", { class: "st-flag " + st.cls, text: st.text.toUpperCase() }),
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

  async function renderArea(code) {
    renderHeadline(code);
    renderFigure(code);
    const box = $("panels");
    if (!areaCache[code]) areaCache[code] = await load("areas/" + code + ".json");
    const data = areaCache[code];
    clear(box);
    if (!data) { box.appendChild(empty("No weekly series for this area yet.")); return; }
    // flagged diseases first, then everything else by category
    const flagged = (r) => r && (r.status === "above" || r.status === "below");
    const ordered = order(code).filter((d) => data.season[d.id]);
    const sections = [
      { name: "Above baseline", items: ordered.filter((d) => data.results[d.id].status === "above") },
      { name: "Below baseline", items: ordered.filter((d) => data.results[d.id].status === "below") },
    ];
    for (const g of summary.groups || []) {
      sections.push({ name: g.name, items: ordered.filter((d) => d.group === g.id && !flagged(data.results[d.id])) });
    }
    const known = new Set((summary.groups || []).map((g) => g.id));
    sections.push({ name: "Other", items: ordered.filter((d) => !known.has(d.group) && !flagged(data.results[d.id])) });
    for (const sec of sections) {
      if (!sec.items.length) continue;
      const grid = el("div", { class: "panels" });
      sec.items.forEach((d) => grid.appendChild(panel(d, data.results[d.id], data.season[d.id])));
      box.appendChild(el("div", { class: "panel-group" },
        el("h3", { class: "panel-group-title", text: sec.name + " · " + sec.items.length }), grid));
    }
  }

  function renderFigure(code) {
    const box = $("fig-rows");
    clear(box);
    const res = summary.results[code] || {};
    for (const d of order(code)) {
      const r = res[d.id];
      const row = el("div", { class: "fig-row" }, el("span", { class: "fig-name", text: d.name }));
      const bar = el("span", { class: "fig-bar", "aria-hidden": "true" });
      if (r.ratio) {
        const lo = axisPos(Math.max(r.lo || 0.25, 0.25)), hi = axisPos(Math.min(r.hi || 4, 4));
        const limits = el("span", { class: "fig-limits" });
        limits.style.left = lo + "%";
        limits.style.width = Math.max(hi - lo, 0) + "%";
        bar.appendChild(limits);
        const p = axisPos(r.ratio);
        const val = el("span", { class: "fig-val" });
        val.style.left = Math.min(p, 50) + "%";
        val.style.width = Math.max(Math.abs(p - 50), 0.6) + "%";
        val.style.background = r.status === "above" ? ABOVE : r.status === "below" ? BELOW : GREY;
        bar.appendChild(val);
      }
      bar.appendChild(el("span", { class: "fig-one" }));
      row.appendChild(bar);
      const st = STATUS[r.status] || STATUS.incomplete;
      row.appendChild(el("span", { class: "fig-ratio " + st.cls, text: r.ratio ? ratioText(r.ratio) : st.text }));
      row.appendChild(el("span", { class: "visually-hidden", text: st.text }));
      box.appendChild(row);
    }
  }

  function setupBaseline() {
    const cur = summary.current;
    $("strip-week").textContent = "MMWR week " + cur.week + " · ending " + fmtDate(cur.week_ending);
    $("strip-updated").textContent = "Updated " + fmtDate(summary.generated);
    $("legend-year").textContent = String(cur.year);
    $("sample-banner").hidden = !summary.sample;
    const yrs = summary.baseline_years;
    $("legend-band").textContent = "Range, " + yrs[0] + "–" + yrs[yrs.length - 1];
    const select = $("area-select");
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
    clear(box);
    const paras = (note && note.paragraphs) || [];
    if (!paras.length) { box.appendChild(el("p", { text: "No note this week." })); return; }
    paras.forEach((p) => box.appendChild(el("p", { text: p })));
    if (note.issue) $("strip-issue").textContent = "Baseline · No. " + note.issue;
  }

  // ---- emerging ------------------------------------------------------------------
  function curve(weekly) {
    const vals = weekly.map((w) => w.new);
    const max = Math.max(1, ...vals) * 1.1;
    const n = Math.max(vals.length - 1, 1);
    const pts = vals.map((v, i) => ((i / n) * 260).toFixed(1) + "," + (58 - (v / max) * 54).toFixed(1));
    return { line: "M" + pts.join(" L"), area: "M0,60 L" + pts.join(" L") + " L260,60 Z" };
  }

  function renderEmerging(data) {
    const box = $("emerging-cards");
    clear(box);
    const colors = { growing: ["#f2804f", "rgba(242,128,79,0.18)"], slowing: ["#8fb2f2", "rgba(143,178,242,0.18)"],
      holding: ["#c9c7be", "rgba(201,199,190,0.14)"] };
    const active = (data && data.active) || [];
    box.hidden = !active.length;
    for (const ev of active) {
      const [stroke, fill] = colors[ev.status] || colors.holding;
      const chart = svg("svg", { viewBox: "0 0 260 60", preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false" });
      if (ev.weekly && ev.weekly.length > 1) {
        const c = curve(ev.weekly);
        chart.appendChild(svg("path", { d: c.area, fill: fill }));
        chart.appendChild(svg("path", { d: c.line, fill: "none", stroke: stroke, "stroke-width": 2.4, "vector-effect": "non-scaling-stroke" }));
      }
      const change = ev.change === null || ev.change === undefined ? "–" : (ev.change > 0 ? "+" : "") + Math.round(ev.change * 100) + "%";
      const card = el("article", { class: "card" },
        el("div", { class: "card-top" },
          el("span", { class: "chip chip-" + ev.status, text: ev.status }),
          el("span", { text: ev.scope })),
        el("h3", { text: ev.pathogen + " · " + ev.place }),
        el("div", { class: "card-meta", text: "Day " + ev.day + " since declared · weekly new cases" }),
        chart,
        el("dl", { class: "stats" },
          el("div", {}, el("dt", { text: "Cases" }), el("dd", { text: fmtNum(ev.cases) })),
          el("div", {}, el("dt", { text: "Deaths" }), el("dd", { text: fmtNum(ev.deaths) })),
          el("div", {}, el("dt", { text: "Last 2 wks" }), el("dd", { text: change }))),
        ev.what_it_means ? el("p", { class: "means" }, el("b", { text: "What it means here: " }), ev.what_it_means) : null,
        el("div", { class: "card-src" },
          ev.source_url ? external(ev.source_url, {}, ev.source_name || "Source") : (ev.source_name || ""),
          " · updated " + (fmtDate(ev.updated) || "–") + (ev.stale ? " · no new report in 14+ days" : "")));
      box.appendChild(card);
    }
    const ended = (data && data.ended) || [];
    const endedBox = $("emerging-ended");
    clear(endedBox);
    if (ended.length) {
      endedBox.appendChild(document.createTextNode("Recently ended: " +
        ended.map((e) => e.pathogen + ", " + e.place + " (declared over " + fmtDate(e.ended) + ")").join(" · ")));
    } else {
      endedBox.hidden = true;
    }
  }

  // ---- rare in the US (from the NNDSS summary) -------------------------------------
  function weeklyBars(values, color, height) {
    const vals = values.map((v) => (v === null || v === undefined ? 0 : v));
    const last = values.reduce((acc, v, i) => (v === null || v === undefined ? acc : i), -1);
    const max = Math.max(1, ...vals);
    const n = values.length, w = 260 / n;
    const chart = svg("svg", { viewBox: "0 0 260 " + height, preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false" });
    chart.appendChild(svg("rect", { x: 0, y: height - 1, width: 260, height: 1, fill: "#3a3a38" }));
    vals.forEach((v, i) => {
      if (i > last || v <= 0) return;
      const h = Math.max(1.5, (v / max) * (height - 2));
      chart.appendChild(svg("rect", { x: (i * w).toFixed(2), y: (height - h).toFixed(2), width: Math.max(w - 1, 1).toFixed(2), height: h.toFixed(2), fill: color }));
    });
    return chart;
  }

  // Watchlist diseases. Off the chart (top of the page) gets: diseases running far above last year nationally,
  // states running far above their own last year, and high-consequence diseases with any case this year.
  // Everything else stays in Rare in the US further down.
  function renderWatch() {
    const box = $("watch-list"), zero = $("watch-zero"), cards = $("emerging-cards"), hcBox = $("hc-list");
    clear(box);
    clear(hcBox);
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
        el("span", { class: "tile-name", text: w.name }),
        el("span", { class: "tile-num", text: fmtNum(w.ytd) }),
        big && w.ratio ? el("span", { class: "tile-ratio", text: w.ratio + "× last year" }) : null,
        el("span", { class: "tile-vs", text: since(w.prev_ytd) }),
        weekly ? el("span", { class: "tile-vs", text: fmtNum(w.last4) + " in the last 4 weeks" }) : null,
        weekly ? weeklyBars(w.weekly, big ? "#f2804f" : "#c9c7be", big ? 64 : 36) : null,
        where ? el("span", { class: "tile-where", text: where + (more > 0 ? " · +" + more + " more" : "") }) : null);
    };
    const surgeTile = (w, st) => el("article", { class: "tile tile-off tile-surge",
        "aria-label": w.name + " in " + st.name + ": " + fmtNum(st.ytd) + " cases this year, " + since(st.prev_ytd) },
      el("span", { class: "tile-name", text: w.name + " · " + st.name }),
      el("span", { class: "tile-num", text: fmtNum(st.ytd) }),
      el("span", { class: "tile-ratio", text: st.ratio ? st.ratio + "× last year" : "none by this week last year" }),
      el("span", { class: "tile-vs", text: since(st.prev_ytd) }),
      el("span", { class: "tile-where", text: "US total " + fmtNum(w.ytd) + " · " + since(w.prev_ytd) }));

    const off = list.filter((w) => w.ytd && w.off_chart);
    const surging = list.filter((w) => w.ytd && !w.off_chart && (w.state_surges || []).length);
    const hc = list.filter((w) => w.ytd && w.high_consequence && !w.off_chart);
    const shown = new Set([...off, ...surging, ...hc].map((w) => w.id));
    for (const w of off) cards.appendChild(tile(w, "big"));
    for (const w of surging) for (const st of w.state_surges) cards.appendChild(surgeTile(w, st));
    if (off.length || surging.length) cards.hidden = false;
    for (const w of hc) hcBox.appendChild(tile(w, "small"));
    $("hc").hidden = !hc.length;

    const rare = list.filter((w) => w.ytd && !shown.has(w.id));
    const none = list.filter((w) => !w.ytd);
    for (const w of rare) box.appendChild(tile(w, "small"));
    if (!rare.length) box.appendChild(el("p", { class: "empty", text: "No other rare conditions reported this year." }));
    zero.textContent = none.length ? "No US cases this year: " + none.map((w) => w.name).join(", ") + "." : "";
    if (summary) $("watch-dek").textContent = "Cases so far in " + summary.current.year + ", compared with the same week of " + prevYear + ".";
  }

  // ---- news (data/news.json, ranked by the news pipeline) -------------------------
  const TIER_LABEL = { agency: "Official", trade: "Specialty", wire: "Wire", national: "National", local: "Local" };
  const TIER_GROUP = { agency: "official", trade: "trade", wire: "news", national: "news", local: "news" };
  const NEWS_SHOWN = 12;

  function renderNews(data, kind) {
    const box = $("news-list");
    clear(box);
    const items = (Array.isArray(data) ? data : []).filter((s) => kind === "all" || TIER_GROUP[s.tier] === kind)
      .slice(0, NEWS_SHOWN);
    if (!items.length) { box.appendChild(empty("No news right now.")); return; }
    for (const s of items) {
      const meta = [s.pathogens.join(", "), s.location, fmtDate(s.published_at)].filter(Boolean).join(" · ");
      box.appendChild(external(s.url, { class: "item" },
        el("span", { class: "item-meta" },
          el("span", { class: "tag tag-" + (s.tier === "agency" ? "official" : "news"), text: TIER_LABEL[s.tier] || s.tier }),
          s.is_novel ? el("span", { class: "tag tag-new", text: "New" }) : null,
          el("span", { text: meta })),
        el("span", { class: "item-title", text: s.title }),
        s.ref ? el("span", { class: "item-ref", text: s.ref }) : null,
        el("span", { class: "item-src", text: (s.outlet || s.domain) + (s.related ? " · +" + s.related + " related" : "") })));
    }
  }

  function setupNews(data) {
    const buttons = document.querySelectorAll("#news-filters button");
    buttons.forEach((b) => b.addEventListener("click", () => {
      buttons.forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      renderNews(data, b.dataset.kind);
    }));
    renderNews(data, "all");
  }

  // ---- papers, trackers, links, subscribe ------------------------------------------
  function renderPapers(data) {
    const box = $("papers-list");
    clear(box);
    const papers = ((data && data.papers) || []).slice(0, 6);
    if (!papers.length) box.appendChild(empty("No papers selected yet."));
    for (const p of papers) {
      const when = p.published ? fmtMonth(p.published) : "";
      box.appendChild(external(p.url, { class: "paper" },
        el("span", { class: "paper-journal" }, p.preprint ? el("span", { class: "tag tag-pre", text: "Preprint" }) : null,
          [p.journal, when].filter(Boolean).join(" · ")),
        el("span", { class: "paper-title", text: p.title }),
        p.why ? el("span", { class: "paper-why", text: p.why }) : null,
        el("span", { class: "item-src", text: [p.authors, p.pathogen, p.place, p.study_type].filter(Boolean).join(" · ") })));
    }
    $("papers-all").hidden = !papers.length;
  }
  function fmtMonth(iso) {
    const d = new Date(iso.slice(0, 7) + "-15T12:00:00Z");
    return isNaN(d) ? "" : d.toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" });
  }

  function renderSite(site) {
    if (!site) return;
    const tbox = $("trackers-list");
    clear(tbox);
    for (const t of site.trackers || []) {
      const kids = [el("span", { class: "tracker-name", text: t.name + (t.url ? " →" : "") }),
        el("span", { text: t.blurb }), el("span", { class: "tracker-status", text: t.status })];
      tbox.appendChild(t.url ? external(t.url, { class: "tracker" }, ...kids) : el("div", { class: "tracker" }, ...kids));
    }
    const links = $("footer-links");
    clear(links);
    const names = { bluesky: "Bluesky", reddit: "Reddit · r/ID_News", github: "GitHub" };
    for (const [k, url] of Object.entries(site.links || {})) links.appendChild(external(url, {}, names[k] || k));
    links.appendChild(el("a", { href: "feed.xml", text: "RSS" }));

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
    const [site, base, note, emerging, newsItems, papers] = await Promise.all(
      ["site.json", "baseline.json", "note.json", "emerging.json", "news.json", "papers.json"].map(load));
    renderSite(site);
    renderNote(note);
    renderEmerging(emerging);
    setupNews(newsItems);
    renderPapers(papers);
    if (base) {
      summary = base;
      setupBaseline();
      renderWatch();
    } else {
      $("headline").textContent = "No baseline data yet.";
      $("strip-week").textContent = "Run the pipeline to load CDC data.";
    }
  }

  document.addEventListener("DOMContentLoaded", main);
})();
