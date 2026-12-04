"use strict";
const $ = (id) => document.getElementById(id);
const fmt = (x, d = 2) => (x == null ? "–" : Number(x).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
const inr = (x) => "₹" + fmt(x, 0);
const cls = (x) => (x > 0 ? "up" : x < 0 ? "dn" : "");
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let scr = {}, token = null, me = "", st = null, quotes = [], sel = "RELIANCE", selQuote = null, tab = "market", klass = "All", lastPf = null;
try { token = localStorage.getItem("ms_token"); me = localStorage.getItem("ms_name") || ""; } catch (e) {}

async function api(path, opts = {}) {
  const h = { "Content-Type": "application/json" };
  if (token) h["X-Token"] = token;
  const ac = new AbortController(), to = setTimeout(() => ac.abort(), 12000);
  let r; try { r = await fetch(path, { ...opts, signal: ac.signal, headers: { ...h, ...(opts.headers || {}) } }); } finally { clearTimeout(to); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 401 && token && path !== "/api/login") { logout(); }
    throw new Error(typeof j.detail === "string" ? j.detail : "Request failed (" + r.status + ")");
  }
  return j;
}

/* ---------------------------------------------------------------- auth */
let signup = true;
function showLogin() {
  $("loginModal").style.display = "flex";
  $("mTitle").textContent = signup ? "Join the contest" : "Log back in";
  $("lGo").textContent = signup ? "Join" : "Log in";
  $("lSwitch").textContent = signup ? "I already have an account" : "Create new account";
  $("lTeam").style.display = $("lTeamL").style.display = signup ? "" : "none";
}
$("lSwitch").onclick = () => { signup = !signup; showLogin(); };
$("lGo").onclick = async () => {
  $("lErr").textContent = "";
  try {
    const body = { name: $("lName").value.trim(), pin: $("lPin").value };
    if (signup) body.team = $("lTeam").value.trim();
    const j = await api(signup ? "/api/register" : "/api/login", { method: "POST", body: JSON.stringify(body) });
    token = j.token; me = j.name;
    try { localStorage.setItem("ms_token", token); localStorage.setItem("ms_name", me); } catch (e) {}
    $("loginModal").style.display = "none";
    onAuth(); refreshAll();
  } catch (e) { $("lErr").textContent = e.message; }
};
function logout() {
  token = null; me = "";
  try { localStorage.removeItem("ms_token"); localStorage.removeItem("ms_name"); } catch (e) {}
  onAuth(); showLogin();
}
$("logout").onclick = logout;
function onAuth() {
  $("who").textContent = me ? "👤 " + me : "";
  $("logout").style.display = token ? "" : "none";
  if (!token) { $("hEquity").textContent = "–"; $("hRet").textContent = ""; }
}

/* ---------------------------------------------------------------- tabs */
document.querySelectorAll("#tabs .tab").forEach((b) => (b.onclick = () => {
  tab = b.dataset.t;
  document.querySelectorAll("#tabs .tab").forEach((x) => x.classList.toggle("on", x === b));
  ["market", "options", "bonds", "portfolio", "board", "news"].forEach((t) => ($("v-" + t).style.display = t === tab ? "" : "none"));
  refreshTab();
}));

/* ---------------------------------------------------------------- state */
function applyState(x) {
  st = x;
  const s = $("status"); s.textContent = st.status.toUpperCase(); s.className = "pill " + st.status;
  $("clock").textContent = `${st.date}  ${st.clock}  ·  day ${st.day + 1}/${st.contest_days}`;
  const b = $("banner");
  if (st.data_source !== "historical" && st.notes.length) { b.style.display = ""; b.textContent = st.notes.join(" "); } else b.style.display = "none";
}

/* ---------------------------------------------------------------- market */
const CLASSES = ["All", "Equity", "Index", "Bond", "Commodity", "FX", "Futures"];
function buildChips() {
  $("chips").innerHTML = "";
  CLASSES.forEach((c) => {
    const b = document.createElement("button"); b.className = "chip" + (c === klass ? " on" : ""); b.textContent = c;
    b.onclick = () => { klass = c; buildChips(); drawQuotes(); }; $("chips").appendChild(b);
  });
}
function match(q) {
  if (klass === "All") return true;
  if (klass === "Futures") return q.kind === "future";
  if (q.kind === "future") return false;
  return q.cls === klass;
}
function applyQuotes(j) {
  quotes = j.quotes;
  $("refs").innerHTML = "USD/INR <b>" + fmt(j.fx.USDINR, 3) + "</b> · EUR/INR <b>" + fmt(j.fx.EURINR, 3) + "</b> · " +
    Object.entries(j.commodities).map(([k, v]) => esc(k) + " <b>" + fmt(v) + "</b>").join(" · ");
  drawQuotes(); updateTicket();
}
function expLabel(q) { return q.kind === "future" ? " (D" + q.expiry_day + ")" : ""; }
function scrCells(q) {
  const r = q.und ? scr[q.und] : null; if (!r) return '<td></td><td></td><td></td><td></td>';
  const rt = r.frating || r.rating;
  return `<td class="num ${r.rsi > 70 ? "dn" : r.rsi < 30 ? "up" : ""}">${r.rsi == null ? "–" : fmt(r.rsi, 0)}</td><td class="num ${cls(r.trend)}">${r.trend == null ? "–" : fmt(r.trend, 1) + "%"}</td><td class="num">${r.pe == null ? "" : fmt(r.pe, 1)}</td><td class="${sigCls(r.rating === "Buy" ? 1 : r.rating === "Sell" ? -1 : 0)}">${esc(r.rating || "")}</td>`;
}
function drawQuotes() {
  const tb = $("qBody"); tb.innerHTML = "";
  quotes.filter(match).forEach((q) => {
    const tr = document.createElement("tr"); if (q.symbol === sel) tr.className = "sel";
    tr.innerHTML = `<td><b>${esc(q.symbol)}</b></td><td class="mut">${esc(q.name)}</td><td class="num">${fmt(q.bid)}</td><td class="num">${fmt(q.ask)}</td><td class="num ${cls(q.chg_pct)}">${fmt(q.chg_pct)}</td>${scrCells(q)}<td class="num">${q.lot}</td>`;
    tr.onclick = () => select(q.symbol); tb.appendChild(tr);
  });
}

/* ---------------------------------------------------------------- selection, chart, ticket */
let optQuotes = {};
function select(sym) { sel = sym; $("tSym").value = sym; drawQuotes(); updateTicket(); loadChart(); }
$("tSym").oninput = () => { sel = $("tSym").value.trim().toUpperCase(); updateTicket(); loadChart(); };
function findQuote(sym) { return quotes.find((q) => q.symbol === sym) || optQuotes[sym] || null; }
function updateTicket() {
  const q = findQuote(sel); selQuote = q;
  $("tName").textContent = q ? q.name + expLabel(q) : "";
  $("tAsk").textContent = q ? fmt(q.ask) : "–"; $("tBid").textContent = q ? fmt(q.bid) : "–";
  $("tInfo").textContent = q ? "lot " + q.lot + " · ≈ " + inr(q.mid * q.lot * (+$("tQty").value || 0)) : "";
  const open = st && st.status === "running" && !!token;
  $("bBuy").disabled = $("bSell").disabled = !open;
}
$("tQty").oninput = updateTicket;
async function place(side) {
  const m = $("msg"); m.className = ""; m.textContent = "…";
  try {
    const j = await api("/api/order", { method: "POST", body: JSON.stringify({ symbol: sel, side, qty: +$("tQty").value }) });
    m.className = "ok"; m.textContent = `${side.toUpperCase()} ${j.qty} × ${j.symbol} @ ${fmt(j.price)} (fee ₹${fmt(j.fee)})`;
    loadPortfolio();
  } catch (e) { m.className = "err"; m.textContent = e.message; }
}
$("bBuy").onclick = () => place("buy"); $("bSell").onclick = () => place("sell");

function lineChart(cv, pts, color) {
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  cv.width = w * dpr; cv.height = h * dpr;
  const g = cv.getContext("2d"); g.scale(dpr, dpr); g.clearRect(0, 0, w, h);
  if (!pts.length) return;
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  let lo = Math.min(...ys), hi = Math.max(...ys); if (hi === lo) { hi += 1; lo -= 1; }
  const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
  const X = (x) => 36 + ((x - xs[0]) / ((xs[xs.length - 1] - xs[0]) || 1)) * (w - 46), Y = (y) => 10 + (1 - (y - lo) / (hi - lo)) * (h - 24);
  g.strokeStyle = "#243049"; g.fillStyle = "#8394b3"; g.font = "10px system-ui"; g.lineWidth = 1;
  for (let i = 0; i <= 4; i++) { const v = lo + ((hi - lo) * i) / 4, y = Y(v); g.beginPath(); g.moveTo(36, y); g.lineTo(w - 6, y); g.stroke(); g.fillText(fmt(v, hi - lo < 5 ? 3 : 1), 2, y + 3); }
  g.strokeStyle = color; g.lineWidth = 1.6; g.beginPath();
  pts.forEach((p, i) => (i ? g.lineTo(X(p[0]), Y(p[1])) : g.moveTo(X(p[0]), Y(p[1])))); g.stroke();
}
async function loadChart() {
  if (!sel) return;
  try {
    const j = await api("/api/history?symbol=" + encodeURIComponent(sel) + "&span=" + 375 * 3);
    const pts = j.points.map((p) => [p.t, p.p]);
    $("chTitle").textContent = j.symbol + " · last 3 days";
    const last = pts[pts.length - 1], first = pts[0];
    $("chPx").innerHTML = last ? `<b>${fmt(last[1])}</b>` : "";
    lineChart($("chart"), pts, last && first && last[1] >= first[1] ? "#2fd18b" : "#ff5d73");
  } catch (e) { lineChart($("chart"), [], "#fff"); $("chTitle").textContent = "Chart · " + sel; }
}

/* ---------------------------------------------------------------- options */
async function loadChain() {
  const und = $("optUnd").value, exp = $("optExp").value;
  const j = await api("/api/chain?underlying=" + und + (exp ? "&expiry=" + exp : ""));
  if (!$("optExp").options.length || $("optExp").dataset.und !== und) {
    $("optExp").innerHTML = j.expiries.map((e) => `<option value="${e}">Expiry D${e}</option>`).join(""); $("optExp").dataset.und = und;
  }
  $("optExp").value = j.expiry;
  $("optInfo").textContent = `Spot ${fmt(j.spot)} · Fwd ${fmt(j.forward)} · ${fmt(j.days_to_expiry, 1)} days · lot ${j.lot}`;
  const tb = $("chainBody"); tb.innerHTML = ""; optQuotes = {};
  const atmI = j.rows.reduce((b, r, i) => (Math.abs(r.strike - j.spot) < Math.abs(j.rows[b].strike - j.spot) ? i : b), 0);
  j.rows.forEach((r, i) => {
    for (const s of ["call", "put"]) optQuotes[r[s].symbol] = { symbol: r[s].symbol, name: `${j.underlying} ${r.strike} ${s === "call" ? "Call" : "Put"} (D${j.expiry}) · IV ${r[s].iv}%`, bid: r[s].bid, ask: r[s].ask, mid: r[s].mid, lot: j.lot, kind: "option" };
    const tr = document.createElement("tr"); if (i === atmI) tr.className = "atm";
    const cell = (sym, v) => `<td class="num" data-s="${esc(sym)}" style="cursor:pointer">${fmt(v)}</td>`;
    tr.innerHTML = cell(r.call.symbol, r.call.bid) + cell(r.call.symbol, r.call.ask) + `<td class="num mut">${r.call.iv}</td><td class="num">${r.call.delta}</td>` +
      `<td style="text-align:center"><b>${fmt(r.strike, r.strike % 1 ? 2 : 0)}</b></td>` +
      cell(r.put.symbol, r.put.bid) + cell(r.put.symbol, r.put.ask) + `<td class="num mut">${r.put.iv}</td><td class="num">${r.put.delta}</td>`;
    tr.querySelectorAll("td[data-s]").forEach((td) => (td.onclick = () => select(td.dataset.s)));
    tb.appendChild(tr);
  });
  updateTicket();
}
$("optUnd").onchange = () => { $("optExp").innerHTML = ""; loadChain(); }; $("optExp").onchange = loadChain;

/* ---------------------------------------------------------------- bonds & curve */
async function loadCurve() {
  const j = await api("/api/curve");
  lineChart($("curveCv"), j.points.map((p) => [Math.log(p.tenor * 4) , p.yield]), "#5b9dff");
  const tb = $("bondBody"); tb.innerHTML = "";
  j.bonds.forEach((b) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><b>${esc(b.symbol)}</b> <span class="mut">${esc(b.name)}</span></td><td class="num">${fmt(b.coupon)}</td><td class="num">${b.years}</td><td class="num">${fmt(b.price, 3)}</td><td class="num">${fmt(b.ytm, 3)}</td><td class="num">${fmt(b.mod_duration)}</td><td class="num">${fmt(b.convexity, 1)}</td><td class="num">${fmt(b.dv01_lot)}</td>`;
    tr.onclick = () => select(b.symbol); tb.appendChild(tr);
  });
}

/* ---------------------------------------------------------------- portfolio */
async function loadPortfolio() {
  if (!token) return;
  const p = lastPf = await api("/api/portfolio");
  $("hEquity").textContent = inr(p.equity); $("hRet").textContent = (p.return_pct >= 0 ? "+" : "") + fmt(p.return_pct, 2) + "%"; $("hRet").className = "num " + cls(p.return_pct);
  $("kpis").innerHTML = [["Starting capital", inr(p.start_cash)], ["Net worth", inr(p.equity)], ["Cash", inr(p.cash)], ["Margin used", inr(p.margin)], ["Free funds", inr(p.free_funds)], ["Realised P&L", inr(p.realized)], ["Fees paid", inr(p.fees)], ["Gross exposure", inr(p.gross_exposure)]]
    .map(([k, v]) => `<div class="kpi"><span class="mut">${k}</span><b>${v}</b></div>`).join("");
  const a = p.allocation, mx = Math.max(100, ...a.rows.map((r) => Math.abs(r.pct)));
  $("alloc").innerHTML = a.rows.map((r) => `<div style="display:flex;align-items:center;gap:8px;margin:4px 0"><span style="width:170px">${esc(r.label)}</span><div style="flex:1;background:var(--panel2);height:12px;border-radius:6px;overflow:hidden"><div style="width:${Math.min(100, Math.abs(r.pct) / mx * 100)}%;height:100%;background:${r.value < 0 ? "var(--dn)" : r.label === "Cash" ? "var(--mut)" : "var(--acc)"}"></div></div><span class="num" style="width:150px">${inr(r.value)} · ${fmt(r.pct, 1)}%</span></div>`).join("") +
    (a.futures_exposure.length ? '<div class="mut" style="margin-top:8px">Futures exposure (notional, backed by margin): ' + a.futures_exposure.map((f) => esc(f.label) + " " + inr(f.notional) + " (" + fmt(f.pct, 0) + "% of capital)").join(" · ") + "</div>" : "");
  const lim = p.max_concentration * 100;
  if (a.concentration.length) $("alloc").innerHTML += `<div style="margin-top:10px"><span class="mut">Largest exposures vs ${lim >= 100 ? "no limit" : "the " + fmt(lim, 0) + "% limit"}: </span>` +
    a.concentration.slice(0, 6).map((c) => `<span class="pill ${Math.abs(c.pct) > lim ? "finished" : Math.abs(c.pct) > lim * 0.8 ? "paused" : ""}" style="margin-right:4px">${esc(c.label)} ${fmt(c.pct, 1)}%</span>`).join("") + "</div>";
  const tb = $("posBody"); tb.innerHTML = "";
  p.positions.forEach((r) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><b>${esc(r.symbol)}</b></td><td class="num">${r.qty}</td><td class="num">${fmt(r.avg)}</td><td class="num">${fmt(r.mid)}</td><td class="num ${cls(r.unrealized)}">${fmt(r.unrealized, 0)}</td><td class="num">${r.delta != null ? fmt(r.delta, 0) : ""}</td><td><button class="tab">Close</button></td>`;
    tr.onclick = () => select(r.symbol);
    tr.querySelector("button").onclick = (ev) => { ev.stopPropagation(); closePos(r); };
    tb.appendChild(tr);
  });
  $("trBody").innerHTML = p.trades.map((t) => `<tr><td class="mut">${esc(t.date)} ${esc(t.clock)}</td><td>${esc(t.symbol)}</td><td class="${t.side === "BUY" ? "up" : "dn"}">${t.side}</td><td class="num">${t.qty}</td><td class="num">${fmt(t.price)}</td><td class="num">${fmt(t.fee)}</td></tr>`).join("");
}
async function closePos(r) {
  sel = r.symbol; $("tSym").value = sel; $("tQty").value = Math.abs(r.qty);
  await place(r.qty > 0 ? "sell" : "buy");
}

/* ---------------------------------------------------------------- leaderboard / news */
async function loadBoard() {
  const j = await api("/api/leaderboard");
  $("lbBody").innerHTML = j.rows.map((r) => `<tr style="${r.name === me ? "background:#1b2a47" : ""}"><td>${r.rank}</td><td><b>${esc(r.name)}</b></td><td class="mut">${esc(r.team)}</td><td class="num">${fmt(r.equity, 0)}</td><td class="num ${cls(r.return_pct)}">${fmt(r.return_pct, 2)}</td><td class="num">${r.trades}</td></tr>`).join("");
}
async function loadNews() {
  const j = await api("/api/news");
  $("newsList").innerHTML = j.news.length ? j.news.map((n) => `<li><span class="mut">${esc(n.date)} ${esc(n.clock)}</span> &nbsp;<b>${esc(n.headline)}</b> <span class="mut">[${esc(n.target)} ${n.target === "RATES" ? (n.shock >= 0 ? "+" : "") + fmt(n.shock * 100, 0) + "bp" : (n.shock >= 0 ? "+" : "") + fmt(n.shock * 100, 1) + "%"}]</span></li>`).join("") : '<li class="mut">No news yet.</li>';
}

/* ---------------------------------------------------------------- loop */
function refreshTab() {
  if (tab === "options") loadChain().catch(() => {});
  if (tab === "bonds") loadCurve().catch(() => {});
  if (tab === "portfolio") loadPortfolio().catch(() => {});
  if (tab === "board") loadBoard().catch(() => {});
  if (tab === "news") loadNews().catch(() => {});
}
let cycle = 0, busy = false, failed = 0;
async function refreshAll(force) {
  // ONE light request (state + quotes) per poll; heavier views every 3rd poll. Skips while the tab is hidden or a request is still in flight.
  if (busy || (document.hidden && force !== true)) return;
  busy = true;
  try {
    const j = await api("/api/live"); applyState(j.state); applyQuotes(j.quotes); failed = 0;
    if (force === true || cycle++ % 4 === 0) { loadChart(); if (token) loadPortfolio().catch(() => {}); refreshTab(); }
  } catch (e) { failed++; console.error(e); }
  finally { busy = false; }
}
function pollLoop() { refreshAll(); setTimeout(pollLoop, Math.min(3000 + failed * 2000, 15000)); }   // 3s, backs off to 15s on errors
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshAll(true); });
buildChips(); onAuth(); $("tSym").value = sel;
if (!token) showLogin();
refreshAll(true); setTimeout(pollLoop, 3000);
window.addEventListener("resize", loadChart);

/* ================================================================ analysis & screener */
let anTab = "tech", anSym = null;
const sigTxt = (s) => (s > 0 ? "Buy" : s < 0 ? "Sell" : "Neutral");
const sigCls = (s) => (s > 0 ? "up" : s < 0 ? "dn" : "mut");
async function loadScreener() { try { scr = (await api("/api/screener")).rows || {}; drawQuotes(); } catch (e) {} }

function drawAnalysisFrom(a) {
  const t = a.technical, f = a.fundamental, b = $("anBody");
  $("anRate").className = "pill " + (anTab === "fund" ? f.rating : t.rating);
  $("anRate").textContent = (anTab === "fund" ? "Fundamental: " + f.rating : "Technical: " + t.rating);
  if (anTab === "tech") {
    const ix = t.indicators, ret = t.returns, r = t.range52;
    b.innerHTML = `<div class="mut" style="margin-bottom:6px">${esc(a.symbol)} · series ${esc(t.series)}${a.tech_note ? " · " + esc(a.tech_note) : ""}</div>
      <div class="mg"><div><span class="mut">RSI(14)</span><b>${fmt(ix.RSI14, 1)}</b></div><div><span class="mut">MACD hist</span><b>${fmt(ix.MACD_HIST, 3)}</b></div><div><span class="mut">ATR(14)</span><b>${fmt(ix.ATR14, 3)}</b></div><div><span class="mut">Stoch(14)</span><b>${fmt(ix.STOCH14, 1)}</b></div><div><span class="mut">%B</span><b>${fmt(ix.PCT_B, 2)}</b></div><div><span class="mut">Vol (20d, ann %)</span><b>${fmt(ix.VOL20, 1)}</b></div></div>
      <div class="mut" style="margin:8px 0 2px">Returns: ${Object.entries(ret).map(([k, v]) => k + " <b class='" + cls(v) + "'>" + (v == null ? "–" : fmt(v, 1) + "%") + "</b>").join(" · ")}</div>
      <div class="mut">52w range ${fmt(r.low)} – ${fmt(r.high)} (${fmt(r.from_high_pct, 1)}% from high)</div>
      <div style="margin-top:8px">${t.signals.map((s) => `<div class="sig"><div>${esc(s.name)}<small>${esc(s.note || "")}</small></div><div class="num">${fmt(s.value)}</div><b class="${sigCls(s.signal)}" style="text-align:right">${sigTxt(s.signal)}</b></div>`).join("")}</div>
      <div class="mut" style="margin-top:6px">Score ${fmt(t.score, 2)} (−1 sell … +1 buy). Not investment advice.</div>`;
  } else if (anTab === "fund") {
    let h = `<div class="mut" style="margin-bottom:6px">${esc(f.name || a.name)}${f.sector ? " · " + esc(f.sector) : ""}${f.valuation ? " · valuation <b>" + esc(f.valuation) + "</b>" : ""}</div>`;
    h += '<div class="mg">' + (f.metrics || []).map((m) => `<div><span class="mut">${esc(m.k)}</span><b>${m.v == null ? "–" : (typeof m.v === "number" ? fmt(m.v, Math.abs(m.v) >= 100 ? 0 : 2) : esc(m.v))}</b></div>`).join("") + "</div>";
    if (f.quality_checks) h += `<div class="mut" style="margin-top:8px">Quality ${f.quality_score}/${f.quality_max}</div><div class="bar"><i style="width:${(100 * f.quality_score) / f.quality_max}%"></i></div>` + f.quality_checks.map((c) => `<div><span class="${c.ok ? "up" : "dn"}">${c.ok ? "✔" : "✘"}</span> ${esc(c.k)}</div>`).join("");
    (f.metrics || []).filter((m) => m.note).forEach((m) => (h += `<div class="mut">${esc(m.k)}: ${esc(m.note)}</div>`));
    if (f.notes) h += f.notes.map((n) => `<div class="mut">${esc(n)}</div>`).join("");
    if (f.note) h += `<div class="mut" style="margin-top:8px">${esc(f.note)}</div>`;
    b.innerHTML = h;
  }
}
async function loadAnalysis() {
  if (!sel) return;
  if (anTab === "dchart") return loadDaily();
  try { const a = await api("/api/analysis?symbol=" + encodeURIComponent(sel)); anSym = sel; drawAnalysisFrom(a); }
  catch (e) { $("anBody").innerHTML = `<span class="mut">No analysis for ${esc(sel)} (options and unknown symbols are not analysed).</span>`; $("anRate").textContent = ""; $("anRate").className = "pill"; }
}
function multiLine(cv, series, h2, rng) {
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  cv.width = w * dpr; cv.height = h * dpr; const g = cv.getContext("2d"); g.scale(dpr, dpr); g.clearRect(0, 0, w, h);
  const all = series.flatMap((s) => s.v.filter((x) => x != null)); if (!all.length) return;
  let lo = Math.min(...all), hi = Math.max(...all); if (rng) { lo = rng[0]; hi = rng[1]; } if (hi === lo) { hi++; lo--; } const n = series[0].v.length;
  const X = (i) => 36 + (i / Math.max(n - 1, 1)) * (w - 46), Y = (y) => 6 + (1 - (y - lo) / (hi - lo)) * (h - 14);
  g.strokeStyle = "#243049"; g.fillStyle = "#8394b3"; g.font = "10px system-ui";
  for (let i = 0; i <= 3; i++) { const v = lo + ((hi - lo) * i) / 3, y = Y(v); g.beginPath(); g.moveTo(36, y); g.lineTo(w - 6, y); g.stroke(); g.fillText(fmt(v, hi - lo < 5 ? 3 : 1), 2, y + 3); }
  (h2 || []).forEach((l) => { const y = Y(l); g.setLineDash([4, 3]); g.beginPath(); g.moveTo(36, y); g.lineTo(w - 6, y); g.stroke(); g.setLineDash([]); });
  series.forEach((s) => { g.strokeStyle = s.c; g.lineWidth = s.w || 1.3; g.beginPath(); let st0 = false; s.v.forEach((y, i) => { if (y == null) return; st0 ? g.lineTo(X(i), Y(y)) : g.moveTo(X(i), Y(y)); st0 = true; }); g.stroke(); });
}
async function loadDaily() {
  const j = await api("/api/chartdaily?symbol=" + encodeURIComponent(sel) + "&n=120").catch(() => null);
  if (!j) { $("anBody").innerHTML = `<span class="mut">No daily chart for ${esc(sel)}.</span>`; return; }
  $("anRate").textContent = ""; $("anRate").className = "pill";
  $("anBody").innerHTML = `<div class="legend"><span style="color:#dbe4f5">● Close</span><span style="color:#f5b94a">● SMA20</span><span style="color:#5b9dff">● SMA50</span><span style="color:#8394b3">● Bollinger</span></div><canvas id="dc1" height="200"></canvas><div class="legend">RSI(14) with 30/70 levels</div><canvas id="dc2" height="90" style="height:90px"></canvas>`;
  multiLine($("dc1"), [{ v: j.bb_upper, c: "#8394b3", w: 1 }, { v: j.bb_lower, c: "#8394b3", w: 1 }, { v: j.sma50, c: "#5b9dff" }, { v: j.sma20, c: "#f5b94a" }, { v: j.close, c: "#dbe4f5", w: 1.7 }]);
  multiLine($("dc2"), [{ v: j.rsi, c: "#2fd18b" }], [30, 70], [0, 100]);
}
$("anTabs").onclick = (e) => { const b = e.target.closest("[data-a]"); if (!b) return; anTab = b.dataset.a; [...$("anTabs").children].forEach((x) => x.classList.toggle("on", x === b)); loadAnalysis(); };

/* ---- hook into existing flow */
const _select = select; select = function (sym) { _select(sym); loadAnalysis(); };
$("tSym").addEventListener("change", loadAnalysis);
setInterval(() => { if (!document.hidden) { loadAnalysis(); loadScreener(); } }, 12000);
loadAnalysis(); loadScreener();
