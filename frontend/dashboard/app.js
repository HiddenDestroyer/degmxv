"use strict";
// Dashboard for the paper-trading agent. Plain JS, no build step, no external CDNs.

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const TOKEN_KEY = "dashboard_token";
let token = "";
try { token = localStorage.getItem(TOKEN_KEY) || ""; } catch (_) { /* storage blocked */ }
// Optional link parameters in the fragment (never sent to the server):
//   #token=...  one-time login   #tab=scanner  open a specific tab
const hashParams = new URLSearchParams(location.hash.slice(1));
if (hashParams.get("token")) {
  token = hashParams.get("token");
  try { localStorage.setItem(TOKEN_KEY, token); } catch (_) { }
}
if (location.hash) history.replaceState(null, "", location.pathname);

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
// num() is also used directly as a table formatter, which passes (value, row): ignore a non-numeric 2nd arg.
const num = (v, d = 2) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "–";
  const dp = typeof d === "number" ? d : 2;
  return Number(v).toLocaleString("en-IN", { minimumFractionDigits: dp, maximumFractionDigits: dp });
};
const inr = v => (v === null || v === undefined) ? "–" : "₹" + num(v);
const pnl = (v, d = 2) => `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v > 0 ? "+" : ""}${num(v, d)}</span>`;
const time = s => s ? esc(s.replace("T", " ").slice(0, 19)) : "–";
const kind = k => k ? `<span class="pill k-${esc(k)}">${esc(k)}</span>` : "";
const fresh = f => f ? `<span class="pill f-${esc(f)}">${esc(f)}</span>` : "";
const label = l => `<span class="pill l-${esc((l || "").split(" ")[0])}">${esc(l)}</span>`;

window.addEventListener("error", e => toast("Dashboard error: " + e.message, 10000));
window.addEventListener("unhandledrejection", e => toast("Dashboard error: " + (e.reason && e.reason.message || e.reason), 10000));

function toast(msg, ms = 4000) {
  const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), ms);
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) };
  const r = await fetch("/api" + path, { ...opts, headers });
  if (r.status === 401) {
    const t = prompt("Dashboard token (see DASHBOARD_TOKEN in the .env file):");
    if (t) { token = t.trim(); try { localStorage.setItem(TOKEN_KEY, token); } catch (_) { } return api(path, opts); }
    throw new Error("unauthorised");
  }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body));
  return body;
}

function table(rows, cols, opts = {}) {
  if (!rows || !rows.length) return `<p class="muted">${opts.empty || "No data."}</p>`;
  const head = cols.map(c => `<th class="${c.num ? "num" : ""}">${esc(c.t)}</th>`).join("");
  const body = rows.map((r, i) => `<tr ${opts.click ? `class="click" data-i="${i}"` : ""}>` +
    cols.map(c => `<td class="${c.num ? "num" : ""}">${c.f ? c.f(r[c.k], r) : esc(r[c.k])}</td>`).join("") + "</tr>").join("");
  return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}
function bindRows(el, rows, fn) { $$("tr.click", el).forEach(tr => tr.addEventListener("click", () => fn(rows[+tr.dataset.i]))); }
const cards = items => items.map(([k, v]) => `<div class="card"><div class="k">${esc(k)}</div><div class="v">${v}</div></div>`).join("");

function lineChart(el, points, baseline) {
  if (!points || points.length < 2) { el.innerHTML = '<p class="muted">Not enough data points yet.</p>'; return; }
  const W = 800, H = 220, P = 36;
  const ys = points.map(p => p.y); if (baseline) ys.push(baseline);
  const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const x = i => P + (i / (points.length - 1)) * (W - 2 * P), y = v => H - P - ((v - lo) / span) * (H - 2 * P);
  const d = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.y).toFixed(1)}`).join(" ");
  const base = baseline ? `<line class="base" x1="${P}" x2="${W - P}" y1="${y(baseline)}" y2="${y(baseline)}"/>` : "";
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="equity curve">${base}<path class="line" d="${d}"/>` +
    `<text x="4" y="${y(hi) + 4}">${num(hi, 0)}</text><text x="4" y="${y(lo) + 4}">${num(lo, 0)}</text>` +
    `<text x="${P}" y="${H - 8}">${esc(points[0].x)}</text><text x="${W - P}" y="${H - 8}" text-anchor="end">${esc(points[points.length - 1].x)}</text></svg>`;
}

function modal(html) { $("#modal-content").innerHTML = html; $("#modal").classList.remove("hidden"); }
$("#modal-close").addEventListener("click", () => $("#modal").classList.add("hidden"));
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") $("#modal").classList.add("hidden"); });

// ------------------------------------------------------------------ status
async function status() {
  try {
    const o = await api("/overview");
    $("#demo-banner").classList.toggle("hidden", !o.simulated_data);
    const m = o.market;
    $("#statusline").innerHTML = [
      `Market: <b>${esc(m.phase)}</b>${m.holiday ? " (" + esc(m.holiday) + ")" : ""}`,
      `Data: <b class="${o.data_connected ? "pos" : "neg"}">${o.data_connected ? "connected" : "not connected"}</b>`,
      `Scheduler: <b class="${o.scheduler_running ? "pos" : "neg"}">${o.scheduler_running ? "running" : "stopped"}</b>`,
      `Mode: <b>${esc(o.mode)}</b>`, time(m.now) + " IST"].join(" · ");
    return o;
  } catch (e) { $("#statusline").textContent = "API error: " + e.message; }
}

// ------------------------------------------------------------------ tabs
const loaders = {
  async overview() {
    const o = await status(); if (!o) return;
    const v = o.valuation;
    $("#ov-cards").innerHTML = cards([
      ["Virtual capital", inr(o.starting_capital)], ["Portfolio value", inr(v.equity)],
      ["Daily P&L", pnl(v.day_pnl)], ["Total P&L", pnl(v.total_pnl)], ["Available cash", inr(v.cash)],
      ["Open positions", v.open_positions], ["Daily loss remaining", `${inr(o.daily_loss_remaining)}${o.daily_limit_hit ? ' <span class="pill neg">LIMIT HIT</span>' : ""}`],
      ["Application", `<span class="${o.scheduler_running ? "pos" : "neg"}">${o.scheduler_running ? "running" : "scheduler stopped"}</span>`],
    ]);
    const pf = await api("/portfolio");
    lineChart($("#ov-curve"), pf.equity_curve.map(p => ({ x: p.ts.slice(0, 16).replace("T", " "), y: p.equity })), o.starting_capital);
    const s = o.last_scan;
    $("#ov-last-scan").innerHTML = s ? `<p>Last scan ${time(s.at)}: ${Object.entries(s.labels).map(([k, n]) => `${label(k)} ${n}`).join(" ")}<br>` +
      `Entries: ${esc(s.entries.join(", ") || "none")} · Exits: ${esc(s.exits.map(x => x.symbol + " " + x.reason).join(", ") || "none")}` +
      `${s.errors.length ? `<br><span class="neg">Issues: ${esc(s.errors.slice(0, 3).join("; "))}</span>` : ""}</p>` : '<p class="muted">No scan since the app started.</p>';
  },
  async market() {
    const m = await api("/market");
    $("#mk-indices").innerHTML = table(Object.entries(m.indices).map(([n, q]) => ({ n, ...(q || {}) })), [
      { t: "Index", k: "n" }, { t: "Last", k: "ltp", num: 1, f: num }, { t: "Change %", k: "change_pct", num: 1, f: v => pnl(v) },
      { t: "Data", k: "data_kind", f: kind }, { t: "Source", k: "source" }, { t: "Timestamp", k: "ts", f: time }], { empty: "Index quotes unavailable from all configured providers." });
    const r = m.regime || {};
    $("#mk-regime").innerHTML = `<p><b>${r.regime_up === true ? '<span class="pos">Supportive (NIFTY 50 above SMA50)</span>' : r.regime_up === false ? '<span class="neg">Risk-off (NIFTY 50 below SMA50)</span>' : "Unknown"}</b></p>` +
      `<p class="small">${esc(r.detail || "")}<br>Last completed session: ${esc(r.last_session || "–")} (${pnl(r.last_session_change_pct)}%) ${kind(r.data_kind)}</p>`;
    $("#mk-sectors").innerHTML = table(m.sectors, [{ t: "Sector", k: "name" }, { t: "Last", k: "ltp", num: 1, f: num },
      { t: "Change %", k: "change_pct", num: 1, f: v => pnl(v) }, { t: "Data", k: "data_kind", f: kind }, { t: "Timestamp", k: "ts", f: time }], { empty: "Sector data unavailable." });
    $("#mk-providers").innerHTML = table(Object.values(m.providers), [{ t: "Provider", k: "name" }, { t: "Configured", k: "configured", f: v => v ? "yes" : "no" },
      { t: "Auth", k: "auth_ok", f: (v, r) => v === true ? '<span class="pos">ok</span>' : v === false ? `<span class="neg">failed</span> ${esc(r.auth_detail)}` : "–" },
      { t: "Last success", k: "last_success", f: time }, { t: "Last error", k: "last_error" }]);
    const n = await api("/news?limit=30");
    $("#mk-news").innerHTML = n.rows.length ? "<ul class='reasons'>" + n.rows.map(x => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.title)}</a> <span class="muted small">${esc(x.source)} · ${time(x.published_at)} ${x.symbols.map(s => `<span class="pill">${esc(s)}</span>`).join(" ")}</span></li>`).join("") + "</ul>" : '<p class="muted">No headlines stored yet (fetched during morning/evening research).</p>';
  },
  async scanner() {
    const d = await api("/scanner");
    $("#sc-meta").textContent = d.generated_at ? `generated ${d.generated_at.replace("T", " ")}` : "";
    const sel = $("#sc-label");
    if (sel.options.length === 1) ["BUY CANDIDATE", "WATCH", "NO TRADE", "DATA UNAVAILABLE"].forEach(l => sel.add(new Option(l, l)));
    const render = () => {
      const f = $("#sc-filter").value.trim().toUpperCase(), l = sel.value;
      const rows = d.rows.filter(r => (!f || r.symbol.includes(f)) && (!l || r.label === l));
      $("#sc-table").innerHTML = table(rows, [
        { t: "Symbol", k: "symbol", f: (v, r) => `<b>${esc(v)}</b><br><span class="small muted">${esc(r.company_name)}</span>` },
        { t: "Price", k: "reference_price", num: 1, f: num }, { t: "Change %", k: "change_pct", num: 1, f: v => pnl(v) },
        { t: "RSI14", k: "rsi14", num: 1, f: v => num(v, 1) }, { t: "Trend", k: "trend" },
        { t: "Score", k: "score", num: 1, f: v => num(v, 1) }, { t: "Signal", k: "label", f: label },
        { t: "Freshness", k: "data_freshness", f: fresh }, { t: "Source", k: "data_source" }, { t: "Price time", k: "price_ts", f: time }],
        { click: true, empty: "No scan yet. Use 'Run scan now' on the Overview tab." });
      bindRows($("#sc-table"), rows, r => showSignal(r.id));
    };
    $("#sc-filter").oninput = render; sel.onchange = render; render();
  },
  async recs() {
    const d = await api("/recommendations");
    const order = ["BUY CANDIDATE", "EXIT", "WATCH", "NO TRADE", "DATA UNAVAILABLE"];
    $("#recs").innerHTML = order.map(l => {
      const rows = d.groups[l] || [];
      return `<div class="panel recgroup"><h3>${label(l)} <small>${rows.length}</small></h3><p class="small muted">${esc(d.definitions[l])}</p>` +
        table(rows.slice(0, l === "NO TRADE" || l === "DATA UNAVAILABLE" ? 15 : 50), [
          { t: "Symbol", k: "symbol" }, { t: "Strategy", k: "strategy" }, { t: "Price", k: "reference_price", num: 1, f: num },
          { t: "Entry", k: "entry_price", num: 1, f: num }, { t: "Stop", k: "stop_loss", num: 1, f: num }, { t: "Target", k: "target", num: 1, f: num },
          { t: "R:R", k: "reward_risk", num: 1, f: v => num(v) }, { t: "Qty", k: "suggested_qty", num: 1, f: v => v ?? "–" },
          { t: "Est. costs", k: "est_costs", num: 1, f: num }, { t: "Score", k: "score", num: 1, f: v => num(v, 1) },
          { t: "Why", k: "risk_notes", f: v => esc((v || [])[0] || "") }], { click: true, empty: "None today." }) + "</div>";
    }).join("");
    order.forEach((l, gi) => bindRows($$(".recgroup")[gi], d.groups[l] || [], r => showSignal(r.id)));
  },
  async portfolio() {
    const d = await api("/portfolio");
    const v = d.valuation;
    $("#pf-cards").innerHTML = cards([["Starting capital", inr(d.account.starting_capital)], ["Equity", inr(v.equity)], ["Cash", inr(v.cash)],
      ["Holdings value", inr(v.holdings_value)], ["Unrealized P&L", pnl(v.unrealized_pnl)], ["Realized P&L (net)", pnl(v.realized_net_total)]]);
    $("#pf-positions").innerHTML = table(d.positions, [{ t: "Symbol", k: "symbol" }, { t: "Strategy", k: "strategy" }, { t: "Qty", k: "qty", num: 1 },
      { t: "Entry", k: "entry_price", num: 1, f: num }, { t: "Current", k: "last_price", num: 1, f: num }, { t: "Stop", k: "stop_loss", num: 1, f: num },
      { t: "Target", k: "target", num: 1, f: num }, { t: "P&L", k: "unrealized_pnl", num: 1, f: v => pnl(v) }, { t: "Price time", k: "last_price_ts", f: time },
      { t: "", k: "id", f: id => `<button data-close="${id}">Close (paper)</button>` }], { empty: "No open paper positions." });
    $$("[data-close]").forEach(b => b.addEventListener("click", async () => {
      if (!confirm("Close this PAPER position at the current fresh price?")) return;
      try { const r = await api(`/positions/${b.dataset.close}/close`, { method: "POST" }); toast(`Closed. Net P&L ₹${num(r.net_pnl)}`); loaders.portfolio(); }
      catch (e) { toast("Not closed: " + e.message); }
    }));
    const s = d.stats;
    $("#pf-stats").innerHTML = table([s], [{ t: "Trades", k: "trades", num: 1 }, { t: "Win rate %", k: "win_rate_pct", num: 1, f: v => num(v, 1) },
      { t: "Avg win", k: "avg_win", num: 1, f: num }, { t: "Avg loss", k: "avg_loss", num: 1, f: num }, { t: "Profit factor", k: "profit_factor", num: 1, f: num },
      { t: "Avg R", k: "avg_r_multiple", num: 1, f: num }, { t: "Max DD %", k: "max_drawdown_pct", num: 1, f: num }, { t: "Fees", k: "total_fees", num: 1, f: num }]);
    lineChart($("#pf-curve"), d.equity_curve.map(p => ({ x: p.ts.slice(0, 16).replace("T", " "), y: p.equity })), d.account.starting_capital);
    try { $("#pf-edge").innerHTML = edgeHtml((await api("/validation")).overall); } catch (e) { $("#pf-edge").textContent = "Edge check unavailable: " + e.message; }
  },
  async journal() {
    const d = await api("/journal");
    $("#jr-trades").innerHTML = table(d.trades, [{ t: "Date", k: "session_date" }, { t: "Symbol", k: "symbol" }, { t: "Strategy", k: "strategy" },
      { t: "Qty", k: "qty", num: 1 }, { t: "Entry", k: "entry_price", num: 1, f: num }, { t: "Exit", k: "exit_price", num: 1, f: num },
      { t: "Stop", k: "stop_loss", num: 1, f: num }, { t: "Target", k: "target", num: 1, f: num }, { t: "Costs", k: "fees", num: 1, f: num },
      { t: "Net P&L", k: "net_pnl", num: 1, f: v => pnl(v) }, { t: "R", k: "r_multiple", num: 1, f: num }, { t: "Outcome", k: "outcome" },
      { t: "Notes", k: "notes", f: v => esc((v || "").slice(0, 40)) || '<span class="muted">add…</span>' }], { click: true, empty: "No closed paper trades yet." });
    bindRows($("#jr-trades"), d.trades, t => {
      modal(`<h3>${esc(t.symbol)} — ${esc(t.outcome)} ${pnl(t.net_pnl)}</h3>
        <p class="small">Entry ${time(t.entry_at)} @ ${num(t.entry_price)} · Exit ${time(t.exit_at)} @ ${num(t.exit_price)} · Slippage assumption ${t.slippage_bps} bps · Data ${esc(t.data_source)} ${fresh(t.data_freshness)}</p>
        <p><b>Entry reason:</b> ${esc(t.entry_reason)}</p><p><b>Exit reason:</b> ${esc(t.exit_reason)}</p>
        <label>Mistakes & observations<textarea id="jr-notes" rows="5">${esc(t.notes)}</textarea></label>
        <div class="actions"><button class="primary" id="jr-save">Save notes</button></div>`);
      $("#jr-save").onclick = async () => { try { await api(`/journal/${t.id}`, { method: "PATCH", body: JSON.stringify({ notes: $("#jr-notes").value }) }); toast("Saved"); $("#modal").classList.add("hidden"); loaders.journal(); } catch (e) { toast(e.message); } };
    });
    $("#jr-rejected").innerHTML = table(d.rejected, [{ t: "Time", k: "at", f: time }, { t: "Symbol", k: "symbol" }, { t: "Reason", k: "reason" }], { empty: "No rejected paper trades." });
    $("#jr-orders").innerHTML = table(d.orders, [{ t: "Time", k: "at", f: time }, { t: "Symbol", k: "symbol" }, { t: "Side", k: "side" }, { t: "Qty", k: "qty", num: 1 },
      { t: "Requested", k: "requested_price", num: 1, f: num }, { t: "Fill", k: "fill_price", num: 1, f: num }, { t: "Fees", k: "fees", num: 1, f: num },
      { t: "Paper", k: "is_paper", f: v => v ? "yes" : "NO" }, { t: "Reason", k: "reason", f: v => esc((v || "").slice(0, 80)) }], { empty: "No paper orders yet." });
  },
  async backtest() {
    const d = await api("/backtests");
    const sel = $("#bt-strategy");
    if (!sel.options.length) Object.entries(d.strategies).forEach(([k, desc]) => { const o = new Option(k, k); o.title = desc; sel.add(o); });
    const f = $("#bt-form");
    if (!f.start.value) { const e = new Date(); e.setDate(e.getDate() - 1); const s = new Date(e); s.setFullYear(e.getFullYear() - 2); f.end.value = e.toISOString().slice(0, 10); f.start.value = s.toISOString().slice(0, 10); }
    $("#bt-runs").innerHTML = table(d.rows, [{ t: "#", k: "id" }, { t: "Created", k: "created_at", f: time }, { t: "Strategy", k: "strategy" },
      { t: "Period", k: "start", f: (v, r) => `${esc(v)} → ${esc(r.end)}` }, { t: "Symbols", k: "symbols", num: 1 }, { t: "Source", k: "data_source" },
      { t: "Trades", k: "trades", num: 1 }, { t: "Return %", k: "total_return_pct", num: 1, f: v => pnl(v) }, { t: "Max DD %", k: "max_drawdown_pct", num: 1, f: num }], { click: true, empty: "No backtests yet." });
    bindRows($("#bt-runs"), d.rows, r => showBacktest(r.id));
  },
  async reports() {
    const d = await api("/reports?limit=60");
    $("#rp-list").innerHTML = table(d.rows, [{ t: "Date", k: "session_date" }, { t: "Kind", k: "kind" }, { t: "Created", k: "created_at", f: time }], { click: true, empty: "No reports yet." });
    bindRows($("#rp-list"), d.rows, async r => { const x = await api(`/reports/${r.id}`); $("#rp-title").textContent = x.title; $("#rp-body").textContent = x.body_md; });
  },
  async system() {
    const d = await api("/system");
    const md = d.market_data;
    $("#sy-cards").innerHTML = cards([
      ["Market data", `<span class="${md.connected ? "pos" : "neg"}">${md.connected ? "connected" : "not connected"}</span>${md.simulated ? " " + kind("SIMULATED") : ""}`],
      ["Broker auth", Object.values(md.providers).filter(p => ["angelone", "openalgo"].includes(p.name)).map(p => `<span class="small">${esc(p.name)}:</span> ${!p.configured ? '<span class="muted">not configured</span>' : p.auth_ok === true ? '<span class="pos">ok</span>' : p.auth_ok === false ? '<span class="neg">failed</span>' : "–"}`).join("<br>") || '<span class="muted">none</span>'],
      ["Fallback data", Object.values(md.providers).filter(p => !["angelone", "openalgo"].includes(p.name)).map(p => `<span class="small">${esc(p.name)}:</span> ${p.configured ? (p.last_error && p.consecutive_failures ? '<span class="neg">failing</span>' : '<span class="pos">enabled</span>') : '<span class="muted">off</span>'}`).join("<br>") || '<span class="muted">none</span>'],
      ["Scheduler", d.scheduler.running ? '<span class="pos">running</span>' : '<span class="neg">stopped</span>'],
      ["Database", d.database.ok ? '<span class="pos">ok</span>' : `<span class="neg">${esc(d.database.detail)}</span>`],
      ["Last successful job", d.scheduler.last_success ? `${esc(d.scheduler.last_success.job)}<br><span class="small">${time(d.scheduler.last_success.at)}</span>` : "–"],
      ["Last error", d.last_error ? `<span class="small neg">${esc(d.last_error.component)}: ${esc(d.last_error.type)}</span><br><span class="small">${time(d.last_error.ts)}</span>` : '<span class="pos">none</span>'],
      ["Uptime", `${Math.floor(d.uptime_seconds / 3600)}h ${Math.floor(d.uptime_seconds % 3600 / 60)}m`],
      ["WebSocket", md.websocket.enabled ? (md.websocket.connected ? '<span class="pos">connected</span>' : '<span class="muted">idle/disconnected</span>') : '<span class="muted">off</span>'],
    ]);
    $("#sy-jobs").innerHTML = table(d.scheduler.jobs, [{ t: "Job", k: "name" }, { t: "Next run", k: "next_run", f: time }]) +
      (d.scheduler.backoff_until ? `<p class="neg small">Data backoff until ${time(d.scheduler.backoff_until)}</p>` : "");
    $("#sy-runs").innerHTML = table(d.scheduler.recent_runs, [{ t: "Job", k: "job" }, { t: "Status", k: "status" }, { t: "Trigger", k: "trigger" }, { t: "Started", k: "started", f: time }, { t: "Detail", k: "detail", f: v => esc((v || "").slice(0, 70)) }]);
    $("#sy-events").innerHTML = table(d.events, [{ t: "Time", k: "ts", f: time }, { t: "Level", k: "level" }, { t: "Kind", k: "kind" }, { t: "Message", k: "message" }]);
    $("#sy-notes").innerHTML = `<p class="small">Telegram: ${d.telegram.configured ? '<span class="pos">configured</span>' : '<span class="muted">not configured — alerts are logged locally as SKIPPED (see docs/TELEGRAM_SETUP.md)</span>'}</p>` +
      table(d.notifications, [{ t: "Time", k: "ts", f: time }, { t: "Kind", k: "kind" }, { t: "Status", k: "status" }, { t: "Message", k: "message" }]);
  },
  async settings() {
    const d = await api("/settings");
    const rt = d.runtime;
    const field = (k, t, type = "number", step = "any") => `<label>${esc(t)}<input name="${k}" type="${type}" step="${step}" value="${esc(rt[k])}"></label>`;
    const check = (k, t, v) => `<label class="check"><input type="checkbox" name="${k}" ${v ? "checked" : ""}> ${esc(t)}</label>`;
    $("#st-risk").innerHTML = [field("risk_per_trade_pct", "Risk per trade (% of equity, max 2)"), field("max_risk_per_trade_inr", "Max risk per trade (₹)"),
      field("max_daily_loss_inr", "Max daily loss (₹)"), field("max_open_positions", "Max open positions", "number", "1"),
      field("max_position_alloc_pct", "Max position allocation (% of equity)"), field("min_price_inr", "Minimum price (penny filter, ₹)"),
      field("min_avg_traded_value_cr", "Min 20-day avg traded value (₹ crore)"), field("max_participation_pct", "Max % of avg daily volume"),
      field("slippage_bps", "Slippage assumption (bps)"), field("stale_quote_seconds", "Stale quote threshold (s)", "number", "1"),
      check("auto_paper_trade", "Auto-execute BUY CANDIDATEs as paper trades", rt.auto_paper_trade),
      check("allow_overnight", "Allow overnight paper positions (default off)", rt.allow_overnight)].join("");
    $("#st-strategy").innerHTML = Object.entries(d.strategies).map(([k, desc]) => `<label class="check" title="${esc(desc)}"><input type="checkbox" name="strategy:${k}" ${rt.strategies.includes(k) ? "checked" : ""}> ${esc(k)}</label>`).join("") +
      [field("monitoring_interval_min", "Monitoring interval (min)", "number", "1"), field("buy_score_threshold", "BUY score threshold"), field("watch_score_threshold", "WATCH score threshold"),
       field("min_reward_risk", "Minimum reward/risk"), field("stop_atr_multiple", "Stop distance (× ATR14)"), field("target_r_multiple", "Target (× risk)"),
       field("max_trigger_distance_pct", "Max % above trigger (no chasing)"), field("no_new_entries_after", "No new entries after (HH:MM)", "text"),
       field("square_off_time", "Square-off time (HH:MM)", "text")].join("");
    $("#st-watchlist").value = rt.watchlist.join(", ");
    $("#st-next").innerHTML = d.next_session_watchlist ? `Next-session watchlist (from evening research): ${esc(d.next_session_watchlist.symbols.join(", ") || "none")}` : "";
    $("#st-fees").innerHTML = Object.entries(rt.fees).map(([k, v]) => `<label>${esc(k)}<input name="fee:${k}" type="number" step="any" value="${esc(v)}"></label>`).join("");
    const prot = rt.protections || {};
    $("#st-prot").innerHTML = Object.entries(prot).map(([k, v]) => typeof v === "boolean"
      ? check("prot:" + k, k === "enabled" ? "Protections enabled (master switch)" : k.replace(/_/g, " "), v)
      : `<label>${esc(k.replace(/_/g, " "))}<input name="prot:${k}" type="number" step="any" value="${esc(v)}"></label>`).join("");
    $("#st-alerts").innerHTML = Object.entries(rt.telegram_alerts).map(([k, v]) => check("alert:" + k, k.replace(/_/g, " "), v)).join("");
    const e = d.environment;
    $("#st-env").innerHTML = `Static config (.env, not editable here): mode ${esc(e.app_mode)}, providers ${esc(e.providers.join(" → "))}, Angel One ${e.angelone_configured ? "configured" : "not configured"}, OpenAlgo ${e.openalgo_configured ? "configured" : "not configured"}, Telegram ${e.telegram_configured ? "configured" : "not configured"}, bound to ${esc(e.bind)}.`;
    $("#st-capital").textContent = inr(rt.starting_capital);
    $("#st-defs").innerHTML = Object.entries(d.definitions).map(([k, v]) => `<p>${label(k)} ${esc(v)}</p>`).join("") +
      `<p class="small muted">Quality score weights (score = 100 × earned ÷ available weights; it is a checklist, not a probability): ${Object.entries(d.score_weights).map(([k, w]) => `${esc(k)} ${w}`).join(", ")}</p>`;
  },
};

async function showSignal(id) {
  const s = await api(`/signals/${id}`);
  const list = (t, xs) => xs && xs.length ? `<p><b>${t}</b></p><ul class="reasons">${xs.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
  const comps = Object.entries((s.score_breakdown || {}).components || {});
  modal(`<h3>${esc(s.symbol)} <span class="muted small">${esc(s.company_name)} · ${esc(s.exchange)}</span> ${label(s.label)}</h3>
    <p class="small">Price ${num(s.reference_price)} at ${time(s.price_ts)} · source ${esc(s.data_source || "–")} ${fresh(s.data_freshness)} · strategy ${esc(s.strategy || "–")} · generated ${time(s.generated_at)}</p>
    ${table([s], [{ t: "Entry", k: "entry_price", num: 1, f: num }, { t: "Stop", k: "stop_loss", num: 1, f: num }, { t: "Target", k: "target", num: 1, f: num },
      { t: "R:R", k: "reward_risk", num: 1, f: num }, { t: "Qty", k: "suggested_qty", num: 1, f: v => v ?? "–" }, { t: "Est. costs", k: "est_costs", num: 1, f: num }, { t: "Score", k: "score", num: 1, f: v => num(v, 1) }])}
    <p><b>Entry trigger:</b> ${esc(s.entry_trigger || "–")}</p>
    ${list("Bullish reasoning", s.bullish)}${list("Bearish reasoning", s.bearish)}${list("Invalidating conditions", s.invalidation)}${list("Risk & data notes", s.risk_notes)}
    ${comps.length ? `<p><b>Score breakdown</b> <span class="small muted">${esc(s.score_breakdown.method)}</span></p>` + table(comps.map(([k, c]) => ({ k, ...c })), [{ t: "Check", k: "k" }, { t: "Weight", k: "weight", num: 1 }, { t: "Earned", k: "earned", num: 1, f: v => v === null ? "excluded" : num(v, 1) }, { t: "Note", k: "note" }]) : ""}
    <p class="small muted">Indicators as of ${esc((s.indicators || {}).as_of || "–")} (completed daily candle): ${Object.entries(s.indicators || {}).filter(([k]) => !["as_of", "trend"].includes(k)).map(([k, v]) => `${esc(k)} ${v === null ? "–" : num(v)}`).join(", ")}</p>`);
}

function edgeHtml(v) {
  if (!v) return '<span class="muted">No edge check for this run (older backtest).</span>';
  const ci = c => c && c.low !== null ? `₹${num(c.low)} to ₹${num(c.high)}` : "–";
  const mc = v.monte_carlo || {};
  return `<p><b>${esc(v.verdict)}</b></p><p>Net P&L per trade, 95% range: ${ci(v.net_per_trade_ci)} · before costs: ${ci(v.gross_per_trade_ci)} · costs per trade ₹${num(v.costs_per_trade)}</p>
    <p>Probabilistic Sharpe ${num(v.psr, 3)} · deflated Sharpe ${num(v.dsr, 3)} (over ${v.n_trials} tried variant(s)) · trades needed at this Sharpe: ${v.min_track_record_trades ?? "never (Sharpe ≤ 0)"}</p>
    <p class="muted">Reshuffled trade order: max drawdown typically ₹${num(mc.max_drawdown_p50)}, bad case (95%) ₹${num(mc.max_drawdown_p95)}; losing streak typically ${mc.losing_streak_p50 ?? "–"}, bad case ${mc.losing_streak_p95 ?? "–"}. Sharpe values are per trade.</p>`;
}

async function showBacktest(id) {
  const r = await api(`/backtests/${id}`);
  const m = r.metrics;
  const seg = (t, x) => x ? `<tr><td>${t}</td><td class="num">${x.trades}</td><td class="num">${pnl(x.total_return_pct)}</td><td class="num">${num(x.max_drawdown_pct)}</td><td class="num">${num(x.win_rate_pct, 1)}</td><td class="num">${num(x.profit_factor)}</td><td class="num">${num(x.total_costs)}</td></tr>` : "";
  $("#bt-result").innerHTML = `<p><b>#${r.id} ${esc(r.strategy)}</b> ${esc(r.start)} → ${esc(r.end)} · ${r.symbols.length} symbols · fill model ${esc(m.fill_model || "stop_first")} · source ${esc(r.data_source)} · dataset <code>${esc((r.dataset_sha256 || "").slice(0, 12))}</code></p>
    <table><thead><tr><th>Segment</th><th class="num">Trades</th><th class="num">Return %</th><th class="num">Max DD %</th><th class="num">Win %</th><th class="num">Profit factor</th><th class="num">Costs ₹</th></tr></thead><tbody>
    ${seg("Full period", m)}${seg(`In-sample (to ${esc(m.split_date)})`, m.in_sample)}${seg("Out-of-sample", m.out_of_sample)}</tbody></table>
    <p class="small">CAGR: ${m.cagr_pct === null ? esc(m.cagr_note) : num(m.cagr_pct) + "%"} · Avg trade return ${num(m.avg_trade_return_pct, 3)}% · Exits ${esc(JSON.stringify(m.exits))} ·
    Benchmark (${esc(m.benchmark.name)}): ${m.benchmark.return_pct === null ? "n/a" : pnl(m.benchmark.return_pct) + "%"}</p>
    <h4>Edge check, full period</h4><div class="small">${edgeHtml(m.validation)}</div>
    ${m.out_of_sample && m.out_of_sample.validation ? `<h4>Edge check, out-of-sample only</h4><div class="small">${edgeHtml(m.out_of_sample.validation)}</div>` : ""}
    <p class="small muted">${esc(m.disclaimer)}</p>`;
  lineChart($("#bt-curve"), r.equity_curve.map(p => ({ x: p.date, y: p.equity })), r.params.starting_capital);
}

$("#bt-form").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target, btn = $("button[type=submit]", f);
  const symbols = f.symbols.value.split(/[\s,]+/).map(s => s.trim().toUpperCase()).filter(Boolean);
  btn.disabled = true; toast("Backtest running… (fetching history can take a minute)", 60000);
  try {
    const r = await api("/backtests", { method: "POST", body: JSON.stringify({ strategy: f.strategy.value, start: f.start.value, end: f.end.value, fill_model: f.fill_model.value, symbols: symbols.length ? symbols : null }) });
    toast(`Backtest #${r.id} done: ${r.metrics.trades} trades`); await loaders.backtest(); showBacktest(r.id);
  } catch (err) { toast("Backtest failed: " + err.message, 8000); } finally { btn.disabled = false; }
});

$("#st-form").addEventListener("submit", async e => {
  e.preventDefault();
  const f = e.target, patch = { fees: {}, protections: {}, telegram_alerts: {}, strategies: [] };
  $$("input", f).forEach(i => {
    if (!i.name || i.id === "st-newcap") return;
    if (i.name.startsWith("fee:")) patch.fees[i.name.slice(4)] = parseFloat(i.value);
    else if (i.name.startsWith("prot:")) patch.protections[i.name.slice(5)] = i.type === "checkbox" ? i.checked : parseFloat(i.value);
    else if (i.name.startsWith("alert:")) patch.telegram_alerts[i.name.slice(6)] = i.checked;
    else if (i.name.startsWith("strategy:")) { if (i.checked) patch.strategies.push(i.name.slice(9)); }
    else if (i.type === "checkbox") patch[i.name] = i.checked;
    else if (i.type === "number") patch[i.name] = parseFloat(i.value);
    else patch[i.name] = i.value;
  });
  patch.watchlist = $("#st-watchlist").value.split(/[\s,]+/).filter(Boolean);
  try { await api("/settings", { method: "PUT", body: JSON.stringify(patch) }); $("#st-msg").innerHTML = '<span class="pos">Saved.</span>'; loaders.settings(); }
  catch (err) { $("#st-msg").innerHTML = `<span class="neg">Not saved: ${esc(err.message)}</span>`; }
});
$("#st-reset").addEventListener("click", async () => {
  const cap = parseFloat($("#st-newcap").value);
  if (!confirm(`Archive the current paper account and start a new one with ₹${cap}?`)) return;
  try { await api("/account/reset", { method: "POST", body: JSON.stringify({ starting_capital: cap, confirm: true }) }); toast("Paper account reset."); loaders.settings(); }
  catch (e) { toast("Reset refused: " + e.message, 6000); }
});
$("#sy-test-tg").addEventListener("click", async () => { const r = await api("/notifications/test", { method: "POST" }); toast("Telegram test: " + r.status); loaders.system(); });
$("#sy-check-auth").addEventListener("click", async () => { toast("Checking…"); await api("/system/check-auth", { method: "POST" }); loaders.system(); });

document.addEventListener("click", async e => {
  const b = e.target.closest("button[data-job]"); if (!b) return;
  b.disabled = true; toast(`Running ${b.dataset.job}…`, 60000);
  try { const r = await api(`/jobs/${b.dataset.job}/run`, { method: "POST" }); toast(`${b.dataset.job}: ${r.status}`); refresh(); }
  catch (err) { toast(`${b.dataset.job} failed: ${err.message}`, 8000); } finally { b.disabled = false; }
});

let current = "overview";
try { current = localStorage.getItem("tab") || "overview"; } catch (_) { }
if (hashParams.get("tab")) current = hashParams.get("tab");
function show(tab) {
  current = tab; try { localStorage.setItem("tab", tab); } catch (_) { }
  $$(".tabs button").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  $$(".tab").forEach(s => s.classList.toggle("active", s.id === "tab-" + tab));
  refresh();
}
async function refresh() {
  try { await loaders[current](); if (current !== "overview") status(); }
  catch (e) { toast("Error: " + e.message, 6000); }
}
$$(".tabs button").forEach(b => b.addEventListener("click", () => show(b.dataset.tab)));
show(loaders[current] ? current : "overview");
// Deep links: #tab=backtest&bt=7 opens a backtest run, #signal=123 opens a signal's explanation.
if (hashParams.get("bt")) showBacktest(+hashParams.get("bt")).catch(e => toast(e.message));
if (hashParams.get("signal")) showSignal(+hashParams.get("signal")).catch(e => toast(e.message));
setInterval(() => { if (!["settings", "backtest"].includes(current) && $("#modal").classList.contains("hidden")) refresh(); }, 30000);
