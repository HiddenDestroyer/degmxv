# free signals: https://194-242-56-10.sslip.io/m/gh
"""Markdown report builders (morning brief, final review, daily report, evening notes)."""
from __future__ import annotations

from datetime import datetime


def _fmt(v, nd: int = 2, suffix: str = "") -> str:
    if v is None:
        return "n/a"
    return f"{v:,.{nd}f}{suffix}" if isinstance(v, (int, float)) else str(v)


def _table(rows: list[dict], cols: list[tuple[str, str]]) -> str:
    if not rows:
        return "_none_\n"
    head = "| " + " | ".join(c[1] for c in cols) + " |\n|" + "---|" * len(cols) + "\n"
    body = "".join("| " + " | ".join(_fmt(r.get(c[0])) if isinstance(r.get(c[0]), (int, float)) else str(r.get(c[0], ""))
                                    for c in cols) + " |\n" for r in rows)
    return head + body


def morning_report(now: datetime, ctx: dict) -> str:
    out = [f"# Morning research - {now:%a %d %b %Y}", "",
           f"_Generated {now:%H:%M:%S} IST. Paper-trading research only - not investment advice._", ""]
    ms = ctx["market_status"]
    out += [f"**Market status:** {ms['phase']} (calendar: {ms['calendar_note']})", ""]
    if ctx.get("missed_note"):
        out += [f"> {ctx['missed_note']}", ""]
    reg = ctx.get("regime", {})
    out += ["## Previous session", f"- {reg.get('detail', 'unavailable')}",
            f"- Last completed session: {reg.get('last_session', 'n/a')}, NIFTY 50 change "
            f"{_fmt(reg.get('last_session_change_pct'), suffix='%')} (source {reg.get('source', 'n/a')}, HISTORICAL)",
            f"- Market regime (NIFTY 50 vs SMA50): {'UP' if reg.get('regime_up') else 'DOWN' if reg.get('regime_up') is False else 'unknown'}", ""]
    ov = ctx.get("overview", {})
    out.append("## Indices (latest quotes)")
    for name, q in (ov.get("indices") or {}).items():
        out.append(f"- **{name}**: " + (f"{_fmt(q['ltp'])} ({_fmt(q['change_pct'], suffix='%')}) at {q['ts']} "
                                         f"[{q['data_kind']}, {q['source']}]" if q else "unavailable"))
    out += ["", "## Sector indices"]
    out.append(_table(ov.get("sectors", []), [("name", "Sector"), ("ltp", "Last"), ("change_pct", "Change %"),
                                               ("data_kind", "Kind"), ("ts", "Timestamp")]))
    gm = ctx.get("global", {})
    out.append("## Overnight global cues")
    if gm.get("available"):
        out.append(_table(gm["items"], [("name", "Market"), ("last", "Last"), ("change_pct", "Change %"),
                                        ("data_kind", "Kind"), ("ts", "Timestamp")]))
    else:
        out.append(f"_Unavailable: {gm.get('detail') or ', '.join(gm.get('errors', [])) or 'no data'}_\n")
    gm2 = ctx.get("gaps_movers", {})
    out += ["## Opening gaps (>= 1%)", _table(gm2.get("gaps", []), [("symbol", "Symbol"), ("gap_pct", "Gap %"),
                                                                     ("open", "Open"), ("prev_close", "Prev close")])]
    out += ["## Unusual price / volume", _table(gm2.get("movers", []), [("symbol", "Symbol"), ("change_pct", "Change %"),
                                                                         ("volume_vs_20d_avg", "Vol vs 20d avg")])]
    news = ctx.get("news", [])
    out.append("## News & announcements (RSS headlines)")
    if news:
        for n in news[:25]:
            tag = f" `{', '.join(n['symbols'])}`" if n.get("symbols") else ""
            out.append(f"- [{n['title']}]({n['url']}) - {n['source']}, {n.get('published_at') or 'time n/a'}{tag}")
    else:
        out.append("_No headlines retrieved._")
    if ctx.get("errors"):
        out += ["", "## Data issues", *[f"- {e}" for e in ctx["errors"]]]
    return "\n".join(out) + "\n"


def daily_report(now: datetime, d: dict) -> str:
    v = d["valuation"]
    out = [f"# Daily paper-trading report - {d['session_date']}", "",
           f"_Generated {now:%H:%M:%S} IST. All trades are SIMULATED paper trades; no real orders were placed._", "",
           "## Portfolio",
           f"- Starting capital: Rs {_fmt(d['starting_capital'])}",
           f"- Equity: Rs {_fmt(v['equity'])}  |  Cash: Rs {_fmt(v['cash'])}  |  Open positions: {v['open_positions']}",
           f"- Day P&L (net of estimated costs): Rs {_fmt(v['day_pnl'])}  |  Total P&L: Rs {_fmt(v['total_pnl'])}",
           f"- Daily loss limit remaining: Rs {_fmt(d['daily_loss_remaining'])}", "",
           "## Signals today",
           ", ".join(f"{k}: {n}" for k, n in d["signal_counts"].items()) or "_no signals recorded_", "",
           "## Trades closed today",
           _table(d["trades"], [("symbol", "Symbol"), ("strategy", "Strategy"), ("qty", "Qty"), ("entry_price", "Entry"),
                                ("exit_price", "Exit"), ("fees", "Costs"), ("net_pnl", "Net P&L"), ("exit_reason", "Exit reason")]),
           "## Rejected paper trades",
           _table(d["rejected"], [("symbol", "Symbol"), ("reason", "Reason")]),
           "## Open positions",
           _table(d["open_positions"], [("symbol", "Symbol"), ("qty", "Qty"), ("entry_price", "Entry"),
                                        ("last_price", "Last"), ("stop_loss", "Stop"), ("target", "Target")]),
           "## Performance to date",
           ", ".join(f"{k}: {_fmt(val) if isinstance(val, (int, float)) else val}" for k, val in d["stats"].items()), "",
           "## Jobs", _table(d["jobs"], [("job_name", "Job"), ("status", "Status"), ("trigger", "Trigger"), ("detail", "Detail")]),
           ]
    if d.get("observations"):
        out += ["## Observations", *[f"- {o}" for o in d["observations"]]]
    return "\n".join(out) + "\n"
