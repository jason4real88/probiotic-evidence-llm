import * as d3 from "https://cdn.jsdelivr.net/npm/d3@7.9.0/+esm";

/* ---------- helpers ---------- */
const D = "data/";
const tooltip = document.getElementById("tooltip");
const fmtInt = d3.format(",");
const pct = (v, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null) e.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return e;
}
function seg(id, options, value, onChange) {
  const root = document.getElementById(id);
  root.setAttribute("role", "group");
  const buttons = options.map(([v, label]) => {
    const b = el("button", { type: "button", "aria-pressed": String(v === value), text: label });
    b.addEventListener("click", () => { buttons.forEach((x) => x.setAttribute("aria-pressed", String(x === b))); onChange(v); });
    return b;
  });
  root.replaceChildren(...buttons);
}
function showTip(evt, nodes) {
  tooltip.replaceChildren(...nodes);
  tooltip.style.display = "block";
  const r = tooltip.getBoundingClientRect();
  let x = evt.clientX + 14;
  let y = evt.clientY + 14;
  if (x + r.width > innerWidth - 8) x = evt.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = evt.clientY - r.height - 14;
  tooltip.style.left = `${x}px`;
  tooltip.style.top = `${y}px`;
}
const hideTip = () => (tooltip.style.display = "none");
const tipTitle = (t) => el("div", { class: "t-title", text: t });
const tipSub = (t) => el("div", { class: "t-sub", text: t });
const tipRow = (value, label, color) => el("div", { class: "t-row" },
  color ? el("span", { class: "key", style: `background:${color}` }) : null, el("b", { text: value }), el("span", { class: "t-sub", text: label }));
const stat = (v, l) => el("div", { class: "stat" }, el("div", { class: "v", text: v }), el("div", { class: "l", text: l }));
const pubmed = (pmid, text) => (pmid ? el("a", { href: `https://pubmed.ncbi.nlm.nih.gov/${pmid}/`, target: "_blank", rel: "noopener", text }) : el("span", { text }));

/* binary classification metrics, as in probevid.evaluate */
function metrics(pairs) {
  let tp = 0, fp = 0, fn = 0, tn = 0;
  for (const [pred, gold] of pairs) {
    if (pred && gold) tp++; else if (pred) fp++; else if (gold) fn++; else tn++;
  }
  const n = tp + fp + fn + tn;
  const sens = tp + fn ? tp / (tp + fn) : null;
  const spec = tn + fp ? tn / (tn + fp) : null;
  const prec = tp + fp ? tp / (tp + fp) : null;
  const wss = sens == null ? null : (tn + fn) / n - (1 - sens);
  const po = (tp + tn) / n;
  const pe = ((tp + fp) * (tp + fn) + (fn + tn) * (fp + tn)) / (n * n);
  const kappa = pe === 1 ? null : (po - pe) / (1 - pe);
  return { tp, fp, fn, tn, n, sens, spec, prec, wss, kappa };
}

/* ---------- data ---------- */
const [scr, elig, trials, effects, M] = await Promise.all(
  ["screening.json", "eligibility.json", "trials.json", "effects.json", "metrics.json"].map((f) => d3.json(D + f)));
const F = Object.fromEntries(scr.fields.map((f, i) => [f, i]));
const records = scr.rows;

/* ---------- tiles ---------- */
function renderTiles() {
  const s = M.screening_title_abstract;
  const fwd = s.tp + s.fp;
  const r = effects.r_results.find((x) => x.outcome === "duration_hours_MD" && x.subset === "verified" && x.method === "DL");
  const cost = d3.sum(M.cost, (c) => c.cost_usd);
  const calls = d3.sum(M.cost, (c) => c.n_calls);
  const tiles = [
    [pct(s.sensitivity), `of Cochrane-included trials kept at screening (${s.studies_found} of ${s.studies_total})`, `Missed: ${s.missed_studies.join(", ")}`],
    [s.wss.toFixed(2), "work saved over sampling at the same recall", `Only ${fmtInt(fwd)} of ${fmtInt(s.n)} records (${pct(fwd / s.n)}) went forward to full text`],
    [`${r.estimate.toFixed(1)} h vs ${r.cochrane_estimate.toFixed(1)} h`, `pooled change in diarrhoea duration: ${r.k} AI-extracted trials vs Cochrane's ${r.cochrane_k}`,
      `95% CI ${r.ci_low.toFixed(1)} to ${r.ci_high.toFixed(1)} vs ${r.cochrane_ci_low.toFixed(1)} to ${r.cochrane_ci_high.toFixed(1)}`],
    [`$${cost.toFixed(2)}`, `for the whole run: ${fmtInt(calls)} requests to ${M.model.replace("claude-", "Claude ").replace(/-(\d)-(\d)$/, " $1.$2").replace("haiku", "Haiku")}`, "0 refusals, 0 errors"],
  ];
  document.getElementById("tiles").replaceChildren(...tiles.map(([big, what, sub]) =>
    el("div", { class: "tile" }, el("div", { class: "big", text: big }), el("div", { class: "what", text: what }), el("div", { class: "ci", text: sub }))));
}

/* ---------- screening ---------- */
const sState = { unsureAs: "include", page: 0 };
const PER_PAGE = 25;
const DEC = { i: "include", u: "unsure", e: "exclude" };
const REASON = (r) => (r ? r.replaceAll("_", " ") : "");
const kept = (dec, unsureAs) => dec === "i" || (dec === "u" && unsureAs === "include");

function confusion(tableId, m, labels) {
  const t = document.getElementById(tableId);
  t.replaceChildren(
    el("tr", {}, el("th", { text: "" }), el("th", { text: labels[0] }), el("th", { text: labels[1] })),
    el("tr", {}, el("th", { text: "Kept (include)" }), el("td", { class: "hit", text: fmtInt(m.tp) }), el("td", { text: fmtInt(m.fp) })),
    el("tr", {}, el("th", { text: "Excluded" }), el("td", { text: fmtInt(m.fn) }), el("td", { class: "hit", text: fmtInt(m.tn) })),
  );
}
function renderScreeningStats() {
  const m = metrics(records.map((r) => [kept(r[F.decision], sState.unsureAs), r[F.gold] === 1]));
  confusion("s-cm", m, ["Cochrane-included trial", "Not included"]);
  document.getElementById("s-stats").replaceChildren(
    stat(pct(m.sens), `sensitivity (${m.tp} of ${m.tp + m.fn} relevant records kept)`),
    stat(pct(m.spec), "specificity"),
    stat(pct(m.prec), "precision of what is kept"),
    stat(m.wss.toFixed(2), "work saved over sampling"),
    stat(fmtInt(m.tp + m.fp), `records to read in full (${pct((m.tp + m.fp) / m.n)})`),
  );
}
function filteredRecords() {
  const q = document.getElementById("s-q").value.trim().toLowerCase();
  const dec = document.getElementById("s-dec").value;
  const gold = document.getElementById("s-gold").value;
  const agree = document.getElementById("s-agree").value;
  return records.filter((r) => {
    if (dec && r[F.decision] !== dec) return false;
    if (gold !== "" && String(r[F.gold]) !== gold) return false;
    if (agree) {
      const k = kept(r[F.decision], sState.unsureAs);
      const g = r[F.gold] === 1;
      const cls = k && g ? "tp" : k ? "fp" : g ? "fn" : "tn";
      if (cls !== agree) return false;
    }
    if (q && !(`${r[F.title]} ${r[F.year]} ${r[F.pmid]} ${r[F.journal] || ""} ${r[F.study_ids] || ""}`.toLowerCase().includes(q))) return false;
    return true;
  });
}
function renderRecords() {
  const rows = filteredRecords();
  const pages = Math.max(1, Math.ceil(rows.length / PER_PAGE));
  sState.page = Math.min(sState.page, pages - 1);
  const slice = rows.slice(sState.page * PER_PAGE, (sState.page + 1) * PER_PAGE);
  document.getElementById("s-list").replaceChildren(...(slice.length ? slice.map((r) => el("div", { class: "rec" },
    el("div", { class: "t" }, pubmed(r[F.pmid], r[F.title])),
    el("div", { class: "m" }, [r[F.year], r[F.journal], `PMID ${r[F.pmid]}`].filter(Boolean).join(" · "),
      r[F.gold] === 1 ? el("span", { class: "tag", text: `Cochrane included: ${r[F.study_ids]}` }) : null),
    el("div", { class: "why" }, el("span", { class: `dec ${r[F.decision]}`, text: DEC[r[F.decision]] }),
      r[F.reason] && r[F.decision] !== "i" ? el("b", { text: `${REASON(r[F.reason])}. ` }) : null,
      r[F.rationale] || "", r[F.confidence] ? el("span", { class: "t-sub", text: ` (confidence: ${r[F.confidence]})` }) : null),
  )) : [el("p", { class: "empty", text: "No records match these filters." })]));
  const pager = document.getElementById("s-pager");
  const prev = el("button", { type: "button", text: "← Previous", disabled: sState.page === 0 ? true : null, onclick: () => { sState.page--; renderRecords(); } });
  const next = el("button", { type: "button", text: "Next →", disabled: sState.page >= pages - 1 ? true : null, onclick: () => { sState.page++; renderRecords(); } });
  pager.replaceChildren(prev, el("span", { text: `${fmtInt(rows.length)} records · page ${sState.page + 1} of ${pages}` }), next);
}
function setupScreening() {
  seg("s-unsure", [["include", "Include (sent to full text)"], ["exclude", "Exclude"]], sState.unsureAs, (v) => { sState.unsureAs = v; renderScreeningStats(); renderRecords(); });
  for (const id of ["s-q", "s-dec", "s-gold", "s-agree"]) {
    document.getElementById(id).addEventListener(id === "s-q" ? "input" : "change", () => { sState.page = 0; renderRecords(); });
  }
  renderScreeningStats();
  renderRecords();
}

/* ---------- eligibility ---------- */
const eState = { unsureAs: "include" };
function renderEligibility() {
  const keptE = (d) => d === "include" || (d === "unsure" && eState.unsureAs === "include");
  const m = metrics(elig.map((r) => [keptE(r.decision), r.gold === "included"]));
  document.getElementById("e-stats").replaceChildren(
    stat(pct(m.sens), `sensitivity (${m.tp} of ${m.tp + m.fn} included trials)`),
    stat(pct(m.spec), `specificity (${m.tn} of ${m.tn + m.fp} excluded)`),
    stat(m.kappa.toFixed(2), "Cohen's κ, include vs exclude"),
    stat(fmtInt(m.fp + m.fn), "disagreements with Cochrane"),
  );
  const onlyDis = document.getElementById("e-dis").checked;
  const rows = elig.filter((r) => !onlyDis || keptE(r.decision) !== (r.gold === "included"));
  const t = document.getElementById("e-table");
  t.replaceChildren(
    el("thead", {}, el("tr", {}, ...["Trial", "Claude", "Cochrane", "Claude's reasoning"].map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows.map((r) => el("tr", {},
      el("td", {}, pubmed(r.pmid, r.study_ids), el("div", { class: "note", style: "margin:2px 0 0", text: r.title })),
      el("td", {}, el("span", { class: `dec ${r.decision[0]}`, text: r.decision }), r.decision !== "include" && r.reason ? el("div", { class: "note", style: "margin:4px 0 0", text: REASON(r.reason) }) : null),
      el("td", {}, el("span", { class: `dec ${r.gold === "included" ? "i" : "e"}`, text: r.gold }), r.cochrane_reason ? el("div", { class: "note", style: "margin:4px 0 0", text: r.cochrane_reason }) : null),
      el("td", { style: "font-size:12.5px", text: r.rationale || "" }),
    ))),
  );
}
function setupEligibility() {
  seg("e-unsure", [["include", "Include"], ["exclude", "Exclude"]], eState.unsureAs, (v) => { eState.unsureAs = v; renderEligibility(); });
  document.getElementById("e-dis").addEventListener("change", renderEligibility);
  renderEligibility();
}

/* ---------- meta-analysis ---------- */
const Z = 1.959963984540054;
function poolRE(ys, vs, method) {
  const k = ys.length;
  if (!k) return null;
  const w = vs.map((v) => 1 / v);
  const sw = d3.sum(w);
  const sw2 = d3.sum(w, (x) => x * x);
  const yFE = d3.sum(ys, (y, i) => w[i] * y) / sw;
  const Q = d3.sum(ys, (y, i) => w[i] * (y - yFE) ** 2);
  let tau2 = k > 1 ? Math.max(0, (Q - (k - 1)) / (sw - sw2 / sw)) : 0;
  if (method === "REML" && k > 1) {
    for (let it = 0; it < 200; it++) {
      const wr = vs.map((v) => 1 / (v + tau2));
      const s1 = d3.sum(wr);
      const s2 = d3.sum(wr, (x) => x * x);
      const s3 = d3.sum(wr, (x) => x ** 3);
      const mu = d3.sum(ys, (y, i) => wr[i] * y) / s1;
      const score = 0.5 * (d3.sum(ys, (y, i) => wr[i] ** 2 * (y - mu) ** 2) - s1 + s2 / s1);
      const info = 0.5 * (s2 - (2 * s3) / s1 + (s2 / s1) ** 2);
      const next = Math.max(0, tau2 + score / info);
      if (Math.abs(next - tau2) < 1e-10) { tau2 = next; break; }
      tau2 = next;
    }
  }
  const wr = vs.map((v) => 1 / (v + tau2));
  const swr = d3.sum(wr);
  const mu = d3.sum(ys, (y, i) => wr[i] * y) / swr;
  const se = Math.sqrt(1 / swr);
  const s2typ = k > 1 ? ((k - 1) * sw) / (sw * sw - sw2) : 0;
  const i2 = k > 1 ? (100 * tau2) / (tau2 + s2typ) : 0;
  return { k, mu, lo: mu - Z * se, hi: mu + Z * se, tau2, i2, Q, weights: wr.map((x) => x / swr) };
}

const mState = { outcome: "md", method: "DL", approx: false, off: new Set() };
function studiesFor() {
  if (mState.outcome === "md") {
    return effects.continuous.map((r) => ({
      ...r, y: r.m_pro - r.m_ctl, v: r.sd_pro ** 2 / r.n_pro + r.sd_ctl ** 2 / r.n_ctl, n: r.n_pro + r.n_ctl,
      eligible: mState.approx || !r.approximated, approx: !!r.approximated,
    }));
  }
  return effects.binary.map((r) => ({
    ...r, y: Math.log((r.ev_pro / r.n_pro) / (r.ev_ctl / r.n_ctl)), v: 1 / r.ev_pro - 1 / r.n_pro + 1 / r.ev_ctl - 1 / r.n_ctl,
    n: r.n_pro + r.n_ctl, eligible: true, approx: false,
  }));
}
function renderMeta() {
  const isMD = mState.outcome === "md";
  document.getElementById("m-approx-wrap").style.display = isMD ? "" : "none";
  const studies = studiesFor().sort((a, b) => (a.year ?? 0) - (b.year ?? 0));
  const used = studies.filter((s) => s.eligible && !mState.off.has(s.study_id));
  const res = poolRE(used.map((s) => s.y), used.map((s) => s.v), mState.method);
  const outcomeKey = isMD ? "duration_hours_MD" : "diarrhoea_48h_RR";
  const ref = effects.r_results.find((r) => r.outcome === outcomeKey);
  const tx = isMD ? (v) => v : Math.exp;
  const fmt = isMD ? (v) => v.toFixed(1) : (v) => v.toFixed(2);

  // layout
  const rowH = 26;
  const W = 900;
  const m = { t: 34, l: 230, r: 250 };
  const rows = studies.length + 3;
  const H = m.t + rows * rowH + 40;
  const vals = studies.flatMap((s) => [s.y - Z * Math.sqrt(s.v), s.y + Z * Math.sqrt(s.v)]);
  const refY = isMD ? [ref.cochrane_ci_low, ref.cochrane_ci_high] : [Math.log(ref.cochrane_ci_low), Math.log(ref.cochrane_ci_high)];
  let [lo, hi] = d3.extent([...vals, ...refY, 0]);
  const padX = (hi - lo) * 0.05;
  const x = d3.scaleLinear().domain([lo - padX, hi + padX]).range([m.l, W - m.r]);
  if (isMD) x.nice();
  const node = document.getElementById("forest");
  node.replaceChildren();
  const svg = d3.select(node).append("svg").attr("viewBox", `0 0 ${W} ${H}`).style("width", "100%").style("height", "auto")
    .attr("role", "img").attr("aria-label", "Forest plot");
  svg.append("text").attr("x", 0).attr("y", 16).attr("class", "lbl").style("font-weight", 600).text("Trial");
  svg.append("text").attr("x", W - m.r + 16).attr("y", 16).attr("class", "lbl").style("font-weight", 600).text(isMD ? "MD, hours [95% CI]" : "Risk ratio [95% CI]");
  svg.append("text").attr("x", W - 6).attr("y", 16).attr("class", "lbl").attr("text-anchor", "end").style("font-weight", 600).text("Weight");
  const yBottom = m.t + rows * rowH;
  svg.append("line").attr("class", "zero").attr("x1", x(0)).attr("x2", x(0)).attr("y1", m.t - 6).attr("y2", yBottom - 4);
  const axis = svg.append("g").attr("class", "axis").attr("transform", `translate(0,${yBottom})`)
    .call(d3.axisBottom(x).ticks(7).tickFormat((v) => (isMD ? `${v}` : d3.format(".2~f")(Math.exp(v)))));
  axis.select(".domain").remove();
  svg.append("text").attr("x", x(0) - 8).attr("y", yBottom + 34).attr("text-anchor", "end").text("← Favours probiotic");
  svg.append("text").attr("x", x(0) + 8).attr("y", yBottom + 34).text("Favours control →");

  const wMax = res ? d3.max(res.weights) : 1;
  studies.forEach((s, i) => {
    const y0 = m.t + i * rowH + rowH / 2;
    const isOn = s.eligible && !mState.off.has(s.study_id);
    const idx = used.indexOf(s);
    const g = svg.append("g").attr("class", `row${isOn ? "" : " off"}`).attr("tabindex", s.eligible ? 0 : null)
      .attr("role", "button").attr("aria-pressed", String(isOn)).attr("aria-label", `${s.study_id}: ${isOn ? "included, click to leave out" : "left out"}`);
    g.append("rect").attr("class", "hit").attr("x", 0).attr("y", y0 - rowH / 2).attr("width", W).attr("height", rowH).attr("fill", "transparent");
    g.append("text").attr("class", "lbl").attr("x", 0).attr("y", y0 + 4).text(`${s.study_id}${s.approx ? " †" : ""}`);
    const ciLo = s.y - Z * Math.sqrt(s.v);
    const ciHi = s.y + Z * Math.sqrt(s.v);
    const color = isOn ? "var(--series-1)" : "var(--axis)";
    g.append("line").attr("x1", x(ciLo)).attr("x2", x(ciHi)).attr("y1", y0).attr("y2", y0).style("stroke", color).attr("stroke-width", 2).attr("stroke-linecap", "round");
    const size = isOn && res ? 6 + 10 * Math.sqrt(res.weights[idx] / wMax) : 6;
    g.append("rect").attr("x", x(s.y) - size / 2).attr("y", y0 - size / 2).attr("width", size).attr("height", size).attr("rx", 1.5).style("fill", color);
    g.append("text").attr("class", "lbl").attr("x", W - m.r + 16).attr("y", y0 + 4).text(`${fmt(tx(s.y))} [${fmt(tx(ciLo))}, ${fmt(tx(ciHi))}]`);
    g.append("text").attr("class", "lbl").attr("x", W - 6).attr("y", y0 + 4).attr("text-anchor", "end")
      .text(isOn && res ? `${(res.weights[idx] * 100).toFixed(1)}%` : s.eligible ? "left out" : "off");
    const toggle = () => {
      if (!s.eligible) return;
      if (mState.off.has(s.study_id)) mState.off.delete(s.study_id); else mState.off.add(s.study_id);
      renderMeta();
    };
    g.on("click", toggle).on("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } })
      .on("pointermove", (e) => showTip(e, [tipTitle(`${s.study_id}${s.year ? ` (${s.year})` : ""}`), tipSub(s.title || ""),
        isMD ? tipRow(`${s.m_pro.toFixed(1)} h vs ${s.m_ctl.toFixed(1)} h`, "mean duration, probiotic vs control")
          : tipRow(`${s.ev_pro}/${s.n_pro} vs ${s.ev_ctl}/${s.n_ctl}`, "diarrhoea ≥ 48 h, probiotic vs control"),
        tipSub(`n = ${s.n_pro} + ${s.n_ctl} · ${s.source === "fulltext" ? "extracted from open full text" : "extracted from abstract"}${s.approx ? " · SD converted from median/IQR" : ""}`),
        tipSub(s.eligible ? (isOn ? "Click to leave this trial out" : "Click to put it back") : "Tick the box above to include converted trials")]))
      .on("pointerleave", hideTip);
  });
  const diamond = (y0, a, mid, b, color, label, text) => {
    svg.append("path").attr("d", `M${x(a)},${y0}L${x(mid)},${y0 - 7}L${x(b)},${y0}L${x(mid)},${y0 + 7}Z`).style("fill", color);
    svg.append("text").attr("class", "lbl").attr("x", 0).attr("y", y0 + 4).style("font-weight", 600).text(label);
    svg.append("text").attr("class", "lbl").attr("x", W - m.r + 16).attr("y", y0 + 4).style("font-weight", 600).text(text);
  };
  const yP = m.t + (studies.length + 0.8) * rowH;
  if (res) diamond(yP, res.lo, res.mu, res.hi, "var(--series-1)", `Pooled, AI-extracted (${res.k} trials)`, `${fmt(tx(res.mu))} [${fmt(tx(res.lo))}, ${fmt(tx(res.hi))}]`);
  const yC = m.t + (studies.length + 2) * rowH;
  const cMid = isMD ? ref.cochrane_estimate : Math.log(ref.cochrane_estimate);
  diamond(yC, refY[0], cMid, refY[1], "var(--series-2)", `Cochrane 2020 (${ref.cochrane_k} trials)`, `${ref.cochrane_estimate.toFixed(2)} [${ref.cochrane_ci_low.toFixed(2)}, ${ref.cochrane_ci_high.toFixed(2)}]`);

  // summary + check against R
  const pooled = document.getElementById("m-pooled");
  if (!res) { pooled.textContent = "Every trial is left out."; return; }
  const n = d3.sum(used, (s) => s.n);
  const subset = isMD ? (mState.approx ? "verified_incl_approx" : "verified") : "verified";
  const r = effects.r_results.find((x2) => x2.outcome === outcomeKey && x2.subset === subset && x2.method === mState.method);
  const allEligibleOn = studies.filter((s) => s.eligible).every((s) => !mState.off.has(s.study_id));
  const est = tx(res.mu);
  const matches = r && allEligibleOn && Math.abs(est - r.estimate) < 0.0015 && Math.abs(tx(res.lo) - r.ci_low) < 0.0015 && Math.abs(tx(res.hi) - r.ci_high) < 0.0015;
  pooled.replaceChildren(
    el("b", { text: isMD ? `${est.toFixed(1)} hours` : `RR ${est.toFixed(2)}` }),
    ` [95% CI ${fmt(tx(res.lo))} to ${fmt(tx(res.hi))}] · ${res.k} trial${res.k === 1 ? "" : "s"}, ${fmtInt(n)} participants · I² ${res.i2.toFixed(1)}% · τ² ${res.tau2.toFixed(isMD ? 1 : 3)} · ${mState.method === "DL" ? "DerSimonian–Laird" : "REML"}`,
    allEligibleOn
      ? (matches ? el("span", { class: "match", text: `✓ same as the R output (metafor: ${r.estimate} [${r.ci_low}, ${r.ci_high}])` }) : null)
      : el("span", { class: "t-sub", text: " · leave-one-out: not in the R output" }),
  );
  document.getElementById("m-note").textContent = isMD
    ? "Mean difference in hours of diarrhoea, probiotic minus control. † Standard deviation converted from median and IQR (Wan 2014), so the trial is off unless the box is ticked. Cochrane pooled 56 trials."
    : "Risk of diarrhoea lasting 48 hours or more, probiotic vs control. Two trials only: this shows the pipeline runs end to end, not a precise estimate.";
}
function setupMeta() {
  seg("m-outcome", [["md", "Duration of diarrhoea (hours)"], ["rr", "Diarrhoea ≥ 48 h (risk ratio)"]], mState.outcome, (v) => { mState.outcome = v; mState.off.clear(); renderMeta(); });
  seg("m-method", [["DL", "DerSimonian–Laird"], ["REML", "REML"]], mState.method, (v) => { mState.method = v; renderMeta(); });
  document.getElementById("m-approx").addEventListener("change", (e) => { mState.approx = e.target.checked; renderMeta(); });
  renderMeta();
}

/* ---------- extraction ---------- */
const ROB = [["rob_sequence", "Random sequence generation"], ["rob_allocation", "Allocation concealment"], ["rob_blinding_participants", "Blinding of participants"],
  ["rob_blinding_outcome", "Blinding of outcome assessment"], ["rob_attrition", "Incomplete outcome data"], ["rob_reporting", "Selective reporting"]];
function renderRob() {
  const R = M.extraction.risk_of_bias;
  const series = [["fulltext", `Open full text (${R.fulltext.rob_sequence.n} trials)`, "var(--series-1)"], ["abstract", `Abstract only (${R.abstract.rob_sequence.n} trials)`, "var(--series-2)"]];
  document.getElementById("rob-legend").replaceChildren(...series.map(([, label, c]) => el("span", {}, el("span", { class: "swatch", style: `background:${c}` }), label)));
  const W = 460;
  const m = { t: 6, r: 44, b: 24, l: 190 };
  const band = 40;
  const H = m.t + ROB.length * band + m.b;
  const y = d3.scaleBand().domain(ROB.map((r) => r[0])).range([m.t, H - m.b]).paddingInner(0.25);
  const x = d3.scaleLinear().domain([0, 1]).range([m.l, W - m.r]);
  const node = document.getElementById("rob-chart");
  node.replaceChildren();
  const svg = d3.select(node).append("svg").attr("viewBox", `0 0 ${W} ${H}`).style("width", "100%").style("height", "auto");
  svg.append("g").attr("class", "gridline").attr("transform", `translate(0,${H - m.b})`)
    .call(d3.axisBottom(x).ticks(5).tickSize(-(H - m.t - m.b)).tickFormat(d3.format(".0%"))).call((g) => g.select(".domain").remove());
  svg.append("g").selectAll("text").data(ROB).join("text").attr("x", m.l - 8).attr("y", (d) => y(d[0]) + y.bandwidth() / 2 + 4).attr("text-anchor", "end").style("fill", "var(--ink)").text((d) => d[1]);
  const bh = Math.min(12, (y.bandwidth() - 2) / 2);
  ROB.forEach(([key, label]) => {
    series.forEach(([src, sl, color], j) => {
      const d = R[src][key];
      const y0 = y(key) + j * (bh + 2);
      const w = x(d.agreement) - x(0);
      const r = Math.min(4, w / 2, bh / 2);
      const x0 = x(0);
      svg.append("path").attr("d", w <= 0 ? "" : `M${x0},${y0}H${x0 + w - r}Q${x0 + w},${y0} ${x0 + w},${y0 + r}V${y0 + bh - r}Q${x0 + w},${y0 + bh} ${x0 + w - r},${y0 + bh}H${x0}Z`).style("fill", color);
      svg.append("text").attr("x", x0 + Math.max(w, 0) + 4).attr("y", y0 + bh - 2).style("font-size", "10.5px").text(pct(d.agreement, 0));
      svg.append("rect").attr("x", x0).attr("y", y0 - 1).attr("width", x(1) - x0).attr("height", bh + 2).attr("fill", "transparent")
        .on("pointermove", (e) => showTip(e, [tipTitle(label), tipRow(pct(d.agreement, 0), `agreement, ${sl}`, color),
          tipSub(`Cohen's κ ${d.kappa == null ? "—" : d.kappa.toFixed(2)} · model said "unclear" ${pct(d.model_unclear, 0)} of the time`)]))
        .on("pointerleave", hideTip);
    });
  });
}
function renderTrials() {
  const onlyMiss = document.getElementById("x-miss").checked;
  const src = document.getElementById("x-src").value;
  const rows = trials.filter((t) => (!onlyMiss || !t.organisms_match) && (!src || t.source === src));
  document.getElementById("x-table").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Trial", "Species: Claude", "Species: Cochrane", "Country", "Quotes"].map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows.map((t) => el("tr", {},
      el("td", {}, pubmed(t.pmid, t.study_id), el("div", { class: "note", style: "margin:2px 0 0", text: t.source === "fulltext" ? "open full text" : "abstract" })),
      el("td", {}, el("span", { style: `color:var(${t.organisms_match ? "--ok" : "--bad"})`, text: t.organisms_match ? "✓ " : "✗ " }), t.organisms_model.join(", ") || "—"),
      el("td", { text: t.organisms_cochrane.join(", ") }),
      el("td", { text: t.country_model.length ? t.country_model.join(", ") : `not stated (${t.country_cochrane.join(", ") || "—"})` }),
      el("td", { class: "num", text: `${t.quotes_verified}/${t.quotes}` }),
    ))),
  );
}
function setupExtraction() {
  const X = M.extraction;
  const nStated = Math.round(X.country_reported * X.country_n);
  document.getElementById("x-stats").replaceChildren(
    stat(pct(X.organism_species_exact), "species list exactly matches Cochrane's"),
    stat(pct(X.organism_genus_exact), "genus list exactly matches"),
    stat(`${Math.round(X.country_accuracy_when_reported * nStated)}/${nStated}`, "countries correct where Claude named one; it left the rest blank rather than guess"),
    stat(pct(X.quote_verification_rate, 0), "of evidence quotes found verbatim in the source"),
  );
  document.getElementById("x-miss").addEventListener("change", renderTrials);
  document.getElementById("x-src").addEventListener("change", renderTrials);
  renderRob();
  renderTrials();
}

/* ---------- cost ---------- */
function renderCost() {
  const TASK = { screen_ta: "Title/abstract screening", eligibility: "Final eligibility", extract: "Data extraction" };
  const order = ["screen_ta", "eligibility", "extract"];
  const rows = [...M.cost].sort((a, b) => order.indexOf(a.task) - order.indexOf(b.task) || a.mode.localeCompare(b.mode));
  const cols = [["Stage", (r) => TASK[r.task] || r.task], ["Mode", (r) => (r.mode === "batch" ? "Message Batches" : "Direct API")], ["Requests", (r) => fmtInt(r.n_calls), 1],
    ["Input tokens", (r) => fmtInt(r.input_tokens), 1], ["Cached input read", (r) => fmtInt(r.cache_read_tokens), 1], ["Output tokens", (r) => fmtInt(r.output_tokens), 1], ["Cost (USD)", (r) => `$${r.cost_usd.toFixed(4)}`, 1]];
  const total = { task: "Total", mode: "", n_calls: d3.sum(rows, (r) => r.n_calls), input_tokens: d3.sum(rows, (r) => r.input_tokens), cache_read_tokens: d3.sum(rows, (r) => r.cache_read_tokens), output_tokens: d3.sum(rows, (r) => r.output_tokens), cost_usd: d3.sum(rows, (r) => r.cost_usd) };
  document.getElementById("cost-table").replaceChildren(
    el("thead", {}, el("tr", {}, ...cols.map(([h, , n]) => el("th", { class: n ? "num" : null, text: h })))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...cols.map(([, f, n]) => el("td", { class: n ? "num" : null, text: f(r) })))),
      el("tr", { style: "font-weight:650" }, ...cols.map(([, f, n], i) => el("td", { class: n ? "num" : null, text: i === 0 ? "Total" : i === 1 ? "" : f(total) })))),
  );
}

/* ---------- boot ---------- */
renderTiles();
setupScreening();
setupEligibility();
setupMeta();
setupExtraction();
renderCost();
