"""Report outputs: machine-readable JSON + self-contained HTML dashboard.

The HTML is a single file with inline CSS and no external assets, so it
renders offline and screenshots cleanly. Every number carries its source
(CoinGecko / Solana RPC) so a judge can trace it.
"""

from __future__ import annotations

import html
import json
import os
from datetime import datetime, timezone

_CSS = """
:root{--bg:#0f1115;--card:#1a1d24;--line:#2a2f3a;--txt:#e8eaf0;--mut:#9aa3b2;
--green:#34c77b;--red:#e5484d;--amber:#f5a524;--blue:#4c9aff;--purple:#8b7cf6}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--txt);
font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:24px 20px 48px}
h1{font-size:26px;margin:4px 0 2px}h2{font-size:19px;margin:28px 0 10px;
border-bottom:1px solid var(--line);padding-bottom:6px}
.sub{color:var(--mut);font-size:13px}.grid{display:grid;grid-template-columns:
repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:16px 0}
.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.stat b{font-size:22px;display:block}.stat span{color:var(--mut);font-size:12px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:9px 8px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mut);font-weight:600}.num{text-align:right;font-variant-numeric:tabular-nums}
.badge{display:inline-block;padding:2px 9px;border-radius:20px;font-size:12px;font-weight:700}
.buy{background:#123f2a;color:var(--green)}.watch{background:#3d2f10;color:var(--amber)}
.avoid{background:#3d1518;color:var(--red)}
.grade{font-weight:800}.bar{height:8px;background:#2a2f3a;border-radius:4px;overflow:hidden;min-width:90px}
.bar i{display:block;height:100%;background:var(--blue)}
.bar i.good{background:var(--green)}.bar i.mid{background:var(--amber)}.bar i.bad{background:var(--red)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:12px 0}
.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;word-break:break-all}
.small{font-size:12px;color:var(--mut)}ul.tight{margin:6px 0;padding-left:18px}
ul.tight li{margin:3px 0;font-size:13px}.pos{color:var(--green)}.neg{color:var(--red)}
footer{margin-top:32px;color:var(--mut);font-size:12px;border-top:1px solid var(--line);padding-top:12px}
"""

def _esc(x) -> str:
    return html.escape("" if x is None else str(x))


def _fmt_usd(x) -> str:
    if x is None:
        return "—"
    if abs(x) >= 1_000_000:
        return f"${x / 1_000_000:.2f}M"
    if abs(x) >= 1_000:
        return f"${x:,.0f}"
    if abs(x) >= 1:
        return f"${x:,.2f}"
    return f"${x:.6f}"


def _fmt_price(x) -> str:
    if x is None:
        return "—"
    if x == 0:
        return "$0"
    if abs(x) < 0.0001:
        return f"${x:.2e}"
    if abs(x) < 1:
        return f"${x:.6f}"
    return f"${x:,.4f}"


def _verdict_badge(v: str) -> str:
    cls = {"BUY": "buy", "WATCH": "watch", "AVOID": "avoid"}.get(v, "watch")
    label = {"BUY": "PAPER CANDIDATE", "WATCH": "WATCH", "AVOID": "AVOID"}.get(v, v)
    return f'<span class="badge {cls}">{label}</span>'


def _score_bar(score: float) -> str:
    cls = "good" if score >= 70 else ("mid" if score >= 40 else "bad")
    return (f'<div class="bar"><i class="{cls}" style="width:{max(2, min(100, score))}%"></i></div>'
            f'<span class="grade">{score:.0f}/100</span>')


def write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def render_dashboard(report: dict, paper_summary: dict | None, path: str) -> None:
    tokens = report.get("tokens", [])
    gen = report.get("generated_at", "")
    sol = report.get("sol_price_usd")
    n_buy = sum(1 for t in tokens if t["verdict"] == "BUY")
    n_watch = sum(1 for t in tokens if t["verdict"] == "WATCH")
    n_avoid = sum(1 for t in tokens if t["verdict"] == "AVOID")

    rows = []
    for t in tokens:
        adv = t.get("advice") or {}
        rows.append(f"""<tr>
<td><b>{_esc(t.get('symbol'))}</b><br><span class="small">{_esc(t.get('name'))}</span><br>
<span class="mono small">{_esc((t.get('mint') or '')[:8])}…{ _esc((t.get('mint') or '')[-4:])}</span></td>
<td>{_esc(t.get('dex'))}<br><span class="small">age {t.get('age_hours')}h</span></td>
<td class="num">{_fmt_price(t.get('price_usd'))}<br>
<span class="small">{(t.get('price_change_h24') or 0):+.1f}% / 24h</span></td>
<td class="num">{_fmt_usd(t.get('reserve_usd'))}<br><span class="small">vol {_fmt_usd(t.get('volume_h24_usd'))}</span></td>
<td class="num">{_fmt_usd(t.get('mcap_usd'))}<br><span class="small">{_esc(t.get('mcap_source') or '')}</span></td>
<td>{_score_bar(t.get('score', 0))}<br><span class="small">grade {t.get('grade')}</span></td>
<td>{_verdict_badge(t.get('verdict'))}<br><span class="small">{_fmt_usd(adv.get('position_usd')) if adv else '—'}</span></td>
</tr>""")

    detail_cards = []
    for t in tokens[:6]:
        dims = t.get("dims", {})
        why = t.get("why", {})
        flags = t.get("flags", [])
        adv = t.get("advice") or {}
        flag_html = ("<ul class='tight'>" + "".join(f"<li>{_esc(f)}</li>" for f in flags) + "</ul>") if flags else ""
        tp = adv.get("take_profits") or []
        tp_html = ", ".join(f"1/3 at {m['multiple']:.0f}x (${m['price_usd']:.6g})" for m in tp)
        if adv.get("position_usd"):
            advice_html = f"""<p class="small">Position advice (paper only): <b>{_fmt_usd(adv.get('position_usd'))}</b>
({adv.get('position_sol')} SOL, {adv.get('units')} units) · stop-loss {_fmt_price(adv.get('stop_loss_usd'))}
(-{int((adv.get('stop_loss_pct') or 0) * 100)}%) · take profits: {tp_html or '—'} ·
max hold {adv.get('max_hold_hours')}h · binding constraint: {_esc(adv.get('binding_constraint'))}</p>"""
        else:
            advice_html = """<p class="small">No position advice — verdict is AVOID, so no paper position is opened.</p>"""
        detail_cards.append(f"""<div class="card">
<h3 style="margin:0 0 4px">{_esc(t.get('symbol'))} — {_esc(t.get('name'))} {_verdict_badge(t.get('verdict'))}</h3>
<div class="small">Score {t.get('score')}/100 (grade {t.get('grade')}) · pool <span class="mono">{_esc(t.get('pool_address') or '')}</span> · DEX {_esc(t.get('dex'))}</div>
<table><tr><th>Dimension</th><th>Score /20</th><th>Why</th></tr>
<tr><td>Volatility</td><td>{dims.get('volatility')}</td><td>{_esc(why.get('volatility'))}</td></tr>
<tr><td>Liquidity</td><td>{dims.get('liquidity')}</td><td>{_esc(why.get('liquidity'))}</td></tr>
<tr><td>Pool health</td><td>{dims.get('pool_health')}</td><td>{_esc(why.get('pool_health'))}</td></tr>
<tr><td>Concentration</td><td>{dims.get('concentration')}</td><td>{_esc(why.get('concentration'))}</td></tr>
<tr><td>Maturity</td><td>{dims.get('maturity')}</td><td>{_esc(why.get('maturity'))}</td></tr></table>
{flag_html}
{advice_html}
<p class="small">Sources: price/volume/pool — CoinGecko Pro; total supply &amp; top-10 holders — Solana RPC;
market cap — {_esc(t.get('mcap_source') or 'n/a')}.</p>
</div>""")

    paper_html = ""
    if paper_summary:
        ps = paper_summary
        ret_cls = "pos" if ps.get("total_return_pct", 0) >= 0 else "neg"
        paper_html = f"""<h2>Paper portfolio</h2>
<div class="grid">
<div class="stat"><b>${ps.get('equity_usd', 0):,.2f}</b><span>equity (paper)</span></div>
<div class="stat"><b class="{ret_cls}">{ps.get('total_return_pct', 0):+.2f}%</b><span>total return</span></div>
<div class="stat"><b>${ps.get('realized_pnl_usd', 0):+,.2f}</b><span>realized P&amp;L</span></div>
<div class="stat"><b>{ps.get('open_positions', 0)}</b><span>open positions</span></div>
<div class="stat"><b>{ps.get('total_trades', 0)}</b><span>paper trades</span></div>
</div>
<p class="small">Simulated only — no real funds. Rules: max 5 positions, max 50% deployed,
stop -20%, take-profit ladder 2x/3x/5x, 72h max hold, daily-loss halt -4%, drawdown halt -20%.</p>"""

    movers = report.get("established_movers", [])
    movers_html = ""
    if movers:
        mrows = "".join(
            f"""<tr><td><b>{_esc(m.get('symbol'))}</b><br><span class="small">{_esc(m.get('name'))}</span></td>
<td>{_esc(m.get('dex'))}</td><td class="num">{_fmt_price(m.get('price_usd'))}</td>
<td class="num">{(m.get('price_change_h24') or 0):+.1f}%</td>
<td class="num">{_fmt_usd(m.get('volume_h24_usd'))}</td>
<td class="num">{_fmt_usd(m.get('mcap_usd'))}</td></tr>"""
            for m in movers
        )
        movers_html = f"""<h2>Established movers — reference only</h2>
<p class="small">Top trending pools by 24h volume. These are established tokens, not
long-tail — shown for context only, not scored and never paper-traded by this agent.</p>
<table><tr><th>Token</th><th>Venue</th><th>Price</th><th>24h</th><th>Vol 24h</th><th>Market cap</th></tr>
{mrows}</table>"""

    html_doc = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>LongTail Scout — Solana long-tail screening</title><style>{_CSS}</style></head><body>
<div class="wrap">
<h1>🔭 LongTail Scout</h1>
<div class="sub">CoinGecko-data AI agent for Solana long-tail tokens · AI Agents track ·
generated { _esc(gen)} · SOL ${_fmt_usd(sol) if sol else '—'}</div>
<div class="grid">
<div class="stat"><b>{len(tokens)}</b><span>tokens screened</span></div>
<div class="stat"><b>{n_buy}</b><span>paper candidates</span></div>
<div class="stat"><b>{n_watch}</b><span>watch</span></div>
<div class="stat"><b>{n_avoid}</b><span>avoid</span></div>
</div>
<h2>Screening table</h2>
<table><tr><th>Token</th><th>Venue</th><th>Price</th><th>TVL / Vol 24h</th>
<th>Market cap</th><th>Risk score</th><th>Verdict / size</th></tr>
{''.join(rows)}
</table>
<p class="small">BUY = paper-trade candidate only (score ≥ 50, TVL ≥ $2,000, 24h volume ≥ $1,000,
top-10 holders ≤ 50%). C-grade candidates trade at minimum size (0.5% account risk).
Sizes are paper sizes for a ${report.get('paper_account_usd', 1000):,.0f}
paper account. Nothing here is financial advice and no real money is involved.</p>
<h2>Top candidates — detail</h2>
{''.join(detail_cards)}
{movers_html}
{paper_html}
<footer>Sources: market &amp; pool data — CoinGecko Pro API (Analyst plan);
token supply &amp; holder concentration — Solana mainnet JSON-RPC (public endpoint).
Market-cap figures marked "estimated" are price (CoinGecko) × total supply (Solana RPC).
Risk framework adapted from crypto-risk / position-sizing / risk-management /
pumpfun-mechanics / dex-pool-analysis skills. For research only — not financial advice.</footer>
</div></body></html>"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html_doc)


def render_paper(paper_summary: dict, positions: list[dict], trades: list[dict], path: str) -> None:
    pos_rows = []
    for p in positions:
        pos_rows.append(f"""<tr><td><b>{_esc(p['symbol'])}</b></td>
<td class="num">{_fmt_price(p['entry_price_usd'])}</td>
<td class="num">{p['units']:,.2f}</td>
<td class="num">{_fmt_usd(p['cost_usd'])}</td>
<td>{_esc(p['opened_at'])}</td>
<td>stop {_fmt_price(p['stop_loss_usd'])} · TP {p.get('tp_hit', 0)}/3 hit</td></tr>""")
    trade_rows = []
    for t in trades[-20:][::-1]:
        cls = "pos" if t.get("pnl_usd", 0) >= 0 else "neg"
        trade_rows.append(f"""<tr><td>{_esc(t['at'])}</td><td>{_esc(t['type'])}</td>
<td><b>{_esc(t['symbol'])}</b></td><td class="num">{t['units']:,.2f}</td>
<td class="num">{_fmt_price(t['price_usd'])}</td>
<td class="num {cls}">{t['pnl_usd']:+,.2f}</td><td>{_esc(t['reason'])}</td></tr>""")
    html_doc = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>LongTail Scout — paper portfolio</title><style>{_CSS}</style></head><body>
<div class="wrap"><h1>📒 LongTail Scout — paper portfolio</h1>
<div class="sub">Simulated only — no real funds. Generated {_esc(datetime.now(timezone.utc).isoformat(timespec='seconds'))}</div>
<div class="grid">
<div class="stat"><b>${paper_summary.get('equity_usd', 0):,.2f}</b><span>equity (paper)</span></div>
<div class="stat"><b>${paper_summary.get('cash_usd', 0):,.2f}</b><span>cash</span></div>
<div class="stat"><b>{paper_summary.get('total_return_pct', 0):+.2f}%</b><span>total return</span></div>
<div class="stat"><b>${paper_summary.get('realized_pnl_usd', 0):+,.2f}</b><span>realized P&amp;L</span></div>
</div>
<h2>Open positions</h2>
<table><tr><th>Token</th><th>Entry</th><th>Units</th><th>Cost</th><th>Opened</th><th>Rules</th></tr>
{''.join(pos_rows) or '<tr><td colspan="6">No open positions.</td></tr>'}
</table>
<h2>Trade log (latest 20)</h2>
<table><tr><th>Time (UTC)</th><th>Side</th><th>Token</th><th>Units</th><th>Price</th><th>P&amp;L</th><th>Reason</th></tr>
{''.join(trade_rows) or '<tr><td colspan="7">No trades yet.</td></tr>'}
</table>
<footer>Paper trading only — nothing here moves real money. Rules: max 5 positions,
max 50% deployed, stop -20%, take-profit ladder 2x/3x/5x, 72h max hold,
daily-loss halt -4%, drawdown halt -20%.</footer>
</div></body></html>"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html_doc)
