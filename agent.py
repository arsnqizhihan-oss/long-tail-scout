#!/usr/bin/env python3
"""LongTail Scout — CLI.

    python3 agent.py ping                     verify CoinGecko key + Solana RPC
    python3 agent.py screen [--limit N]       discover, score, advise
    python3 agent.py analyze <mint>           deep dive on one token
    python3 agent.py paper [--account USD]    run paper-trade rules on latest screen
    python3 agent.py dashboard                regenerate HTML views from last report

Config in .env (see .env.example). Standard library only.
Paper trading only — no real funds, no real trades.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from longtail.coingecko import CoinGeckoClient, CoinGeckoError
from longtail.solana import SolanaRpcClient
from longtail import scoring
from longtail import paper as paper_mod
from longtail import report as report_mod

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
REPORT_PATH = os.path.join(DATA_DIR, "report.json")
PORTFOLIO_PATH = os.path.join(DATA_DIR, "portfolio.json")
DASHBOARD_PATH = os.path.join(DATA_DIR, "dashboard.html")
PAPER_PATH = os.path.join(DATA_DIR, "paper.html")


def load_env() -> dict:
    env: dict[str, str] = {}
    for path in (os.path.join(BASE_DIR, ".env"),):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items() if k in
                ("COINGECKO_API_KEY", "PAPER_ACCOUNT_USD", "SOLANA_RPC_URL")})
    return env


def clients(env: dict):
    cg = CoinGeckoClient(env.get("COINGECKO_API_KEY", ""))
    rpc = SolanaRpcClient(
        env.get("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com"),
        cache_path=os.path.join(DATA_DIR, "rpc_cache.json"),
    )
    return cg, rpc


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


# ---------------------------------------------------------------- ping
def cmd_ping(env: dict) -> int:
    cg, rpc = clients(env)
    ok = cg.ping()
    print(f"CoinGecko Pro ping: {'OK (gecko_says)' if ok else 'FAILED'}")
    print(f"SOL price: ${cg.sol_price_usd():,.2f} (source: coingecko)")
    print(f"Solana RPC slot: {rpc.get_slot():,} (source: solana-rpc)")
    return 0 if ok else 1


# DEX programs that mean "graduated to real AMM trading" (vs launchpads).
# Launchpads (pump-fun, bags-fm, ...) are bonding curves, not graduation.
GRADUATED_DEXES = {
    "raydium", "raydium-clmm", "pumpswap", "meteora", "meteora-dlmm",
    "orca", "orca-whirlpool", "jupiter",
}


def _is_graduated(dexes: set[str], top_pools: list[str]) -> bool:
    if any(d in GRADUATED_DEXES for d in dexes):
        return True
    return any(
        ("raydium" in str(x).lower()) or ("pumpswap" in str(x).lower())
        for x in top_pools
    )


# -------------------------------------------------------------- screen
def enrich_and_score(cg: CoinGeckoClient, rpc: SolanaRpcClient,
                     new_pools: list[dict], account_usd: float,
                     sol_price: float, enrich_limit: int = 8) -> list[dict]:
    """Two-pass screen of genuinely new (long-tail) pools.

    Pass 1: de-dupe by mint (keep newest pool), age < 14 days, TVL >= $100;
    score on CoinGecko data only.
    Pass 2: RPC-enrich the top `enrich_limit` by pass-1 score (supply +
    top-10 holders) and re-score with real on-chain data. The public RPC
    endpoint rate-limits heavily, so only the top few get enriched.
    """
    by_mint: dict[str, dict] = {}
    dexes: dict[str, set] = {}
    for p in new_pools:
        m = p["mint"]
        dexes.setdefault(m, set()).add(p["dex"])
        created = p.get("pool_created_at") or ""
        if m not in by_mint or created > (by_mint[m].get("pool_created_at") or ""):
            by_mint[m] = p
    cands = []
    for p in by_mint.values():
        if (p["reserve_usd"] or 0) < 100 or not p["price_usd"]:
            continue
        age = scoring._age_hours(p.get("pool_created_at"))
        if age is not None and age > 14 * 24:
            continue
        cands.append(p)
    # pass 1: CoinGecko-only score (concentration unknown -> conservative 5)
    prelim = []
    for p in cands:
        s = scoring.score_token(p, {"supply": None, "top10_pct": None}, False)
        prelim.append((s["score"], p))
    prelim.sort(key=lambda x: x[0], reverse=True)

    # graduation check in one batched call (top pools per token)
    graduated: dict[str, bool] = {}
    try:
        details = cg.tokens_multi([p["mint"] for _, p in prelim[:enrich_limit]])
        for d in details:
            graduated[d["address"]] = _is_graduated(
                dexes.get(d["address"], set()), d.get("top_pools", [])
            )
    except CoinGeckoError as e:
        print(f"  (graduation check skipped: {e})")

    results: list[dict] = []
    for _, p in prelim[:enrich_limit]:
        mint = p["mint"]
        supply = rpc.get_token_supply(mint)
        top10 = rpc.top10_pct(mint, supply["supply"]) if supply else None
        if supply:
            time.sleep(2)  # public RPC rate limits: space out calls
        rpc_data = {"supply": supply["supply"] if supply else None,
                    "top10_pct": top10}
        scored = scoring.score_token(p, rpc_data, graduated.get(mint, False))
        advice = scoring.position_size(
            account_usd, scored["grade"], p["price_usd"],
            p["reserve_usd"] or 0, sol_price,
        ) if scored["verdict"] in ("BUY", "WATCH") else None
        token = {
            **{k: p[k] for k in ("pool_address", "dex", "name", "symbol", "token_name",
                                 "mint", "price_usd", "price_change_h1", "price_change_h6",
                                 "price_change_h24", "volume_h24_usd", "volume_h1_usd",
                                 "reserve_usd", "fdv_usd", "pool_created_at", "txns_h24")},
            "supply_total": supply["supply"] if supply else None,
            "decimals": supply["decimals"] if supply else p.get("decimals"),
            "top10_pct": top10,
            "has_hidden_unicode": bool(p.get("has_hidden_unicode")),
            "all_dexes": sorted(dexes.get(mint, set())),
            **scored,
            "advice": advice,
            "sources": {
                "price": "coingecko", "volume": "coingecko", "pool": "coingecko",
                "supply": "solana-rpc", "top10_holders": "solana-rpc",
            },
        }
        results.append(token)
    results.sort(key=lambda t: t["score"], reverse=True)
    return results, len(cands)


def cmd_screen(env: dict, limit: int) -> int:
    cg, rpc = clients(env)
    account_usd = float(env.get("PAPER_ACCOUNT_USD", "1000"))
    print("LongTail Scout — screening Solana long-tail tokens")
    print("Sources: CoinGecko Pro (prices/pools) + Solana RPC (supply/holders)")
    sol_price = cg.sol_price_usd()
    print(f"SOL price: ${sol_price:,.2f}")
    print("Fetching new pools (3 pages) + trending pools ...")
    new = cg.new_pools(60, pages=3)
    trending = cg.trending_pools(limit)
    print(f"  {len(new)} new pools, {len(trending)} trending pools fetched")
    tokens, n_cands = enrich_and_score(cg, rpc, new, account_usd, sol_price)
    # trending pools are established movers — reference only, not long-tail
    movers = []
    seen = set()
    for p in sorted(trending, key=lambda x: x["volume_h24_usd"] or 0, reverse=True):
        if p["mint"] in seen:
            continue
        seen.add(p["mint"])
        movers.append({
            "symbol": p["symbol"], "name": p["token_name"], "mint": p["mint"],
            "price_usd": p["price_usd"], "price_change_h24": p["price_change_h24"],
            "volume_h24_usd": p["volume_h24_usd"], "reserve_usd": p["reserve_usd"],
            "mcap_usd": p["mcap_usd"], "dex": p["dex"],
        })
        if len(movers) >= 5:
            break
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sol_price_usd": sol_price,
        "paper_account_usd": account_usd,
        "screened_new_pools": n_cands,
        "tokens": tokens,
        "established_movers": movers,
        "disclaimer": "Research only — not financial advice. Paper trading only.",
    }
    report_mod.write_json(REPORT_PATH, report)
    pf = paper_mod.load_portfolio(PORTFOLIO_PATH, account_usd)
    ps = paper_mod.summary(pf, {})
    report_mod.render_dashboard(report, ps, DASHBOARD_PATH)
    print(f"\n{n_cands} new long-tail pools passed the pre-filter; "
          f"{len(tokens)} enriched with on-chain data.")
    print(f"\n{'#':>2} {'SYMBOL':<10} {'SCORE':>6} {'GRADE':>5}  {'VERDICT':<15} {'TVL':>10}  {'MCAP':>10}  {'SIZE':>8}")
    for i, t in enumerate(tokens, 1):
        adv = t.get("advice") or {}
        print(f"{i:>2} {str(t.get('symbol'))[:10]:<10} {t['score']:>5.0f}/100 {t['grade']:>5}  "
              f"{t['verdict']:<15} {_fmt_usd(t.get('reserve_usd')):>10}  "
              f"{_fmt_usd(t.get('mcap_usd')):>10}  {_fmt_usd(adv.get('position_usd')):>8}")
    n_buy = sum(1 for t in tokens if t["verdict"] == "BUY")
    print(f"\n{n_buy} paper candidate(s), {len(tokens)} screened.")
    print(f"Report:  {REPORT_PATH}")
    print(f"Dashboard:{DASHBOARD_PATH}")
    print("Next: python3 agent.py paper   (run paper-trade rules on these candidates)")
    return 0


# ------------------------------------------------------------- analyze
def cmd_analyze(env: dict, mint: str) -> int:
    cg, rpc = clients(env)
    account_usd = float(env.get("PAPER_ACCOUNT_USD", "1000"))
    sol_price = cg.sol_price_usd()
    details = cg.tokens_multi([mint])
    if not details:
        print(f"No CoinGecko data for mint {mint} (not indexed).")
        return 1
    d = details[0]
    # the token's main pool: most liquid base-side pool for this mint
    pools = cg.token_pools(mint, limit=5)
    if not pools:
        print(f"Token {d.get('symbol')} ({d.get('name')}) is indexed but has no "
              "base-side pool on Solana — cannot score pool data.")
        return 1
    pool = pools[0]
    supply = rpc.get_token_supply(mint)
    top10 = rpc.top10_pct(mint, supply["supply"]) if supply else None
    graduated = _is_graduated({pool["dex"]}, [])
    scored = scoring.score_token(pool, {"supply": supply["supply"] if supply else None,
                                        "top10_pct": top10}, graduated)
    advice = scoring.position_size(account_usd, scored["grade"], pool["price_usd"],
                                   pool["reserve_usd"] or 0, sol_price)
    print(f"\n{d.get('symbol')} — {d.get('name')}  ({mint})")
    print(f"Price: ${pool['price_usd']:.6g}  |  24h: {pool['price_change_h24']:+.1f}%  |  "
          f"TVL: {_fmt_usd(pool['reserve_usd'])}  |  Vol24h: {_fmt_usd(pool['volume_h24_usd'])}")
    print(f"Market cap: {_fmt_usd(scored['mcap_usd'])} ({scored['mcap_source']})")
    print(f"Top-10 holders: {top10 if top10 is not None else 'n/a'}% of supply (solana-rpc)")
    print(f"\nRisk score: {scored['score']}/100 — grade {scored['grade']} — verdict {scored['verdict']}")
    for k, v in scored["dims"].items():
        print(f"  {k:<14} {v:>4.0f}/20  {scored['why'][k]}")
    for f in scored["flags"]:
        print(f"  ! {f}")
    print(f"\nPaper position (account ${account_usd:,.0f}): {_fmt_usd(advice['position_usd'])} "
          f"({advice['position_sol']} SOL) — binding: {advice['binding_constraint']}")
    print(f"Stop-loss: {_fmt_usd(advice['stop_loss_usd'])} (-20%) | "
          f"TPs: " + ", ".join(f"{m['multiple']:.0f}x" for m in advice["take_profits"]))
    return 0


# --------------------------------------------------------------- paper
def cmd_paper(env: dict) -> int:
    cg, rpc = clients(env)
    account_usd = float(env.get("PAPER_ACCOUNT_USD", "1000"))
    if not os.path.exists(REPORT_PATH):
        print("No report found — run `python3 agent.py screen` first.")
        return 1
    with open(REPORT_PATH, encoding="utf-8") as f:
        report = json.load(f)
    pf = paper_mod.load_portfolio(PORTFOLIO_PATH, account_usd)

    # refresh prices for open positions + candidates via pool addresses
    addrs, mint_to_pool = [], {}
    for pos in pf["positions"]:
        if pos.get("mint"):
            mint_to_pool[pos["mint"]] = None
    # pool addresses live in the report tokens
    pool_of = {t["mint"]: t["pool_address"] for t in report["tokens"]}
    for mint in list(mint_to_pool):
        if pool_of.get(mint):
            addrs.append(pool_of[mint])
            mint_to_pool[mint] = pool_of[mint]
    # also refresh candidate pools so a drained candidate is never (re-)opened
    cand_pool_of = {t["mint"]: t["pool_address"] for t in report["tokens"]
                    if t["verdict"] == "BUY"}
    for mint, paddr in cand_pool_of.items():
        if paddr and paddr not in addrs:
            addrs.append(paddr)
    prices: dict[str, float] = {}
    reserves: dict[str, float] = {}
    pool_detail: dict = {}
    if addrs:
        pool_detail = cg.pools_detail(addrs)
        for mint, paddr in mint_to_pool.items():
            if paddr and paddr in pool_detail:
                prices[mint] = pool_detail[paddr]["price_usd"]
                reserves[mint] = pool_detail[paddr]["reserve_usd"]
    for t in report["tokens"]:
        prices.setdefault(t["mint"], t["price_usd"])

    log: list[dict] = []
    stats = paper_mod.update_positions(pf, prices, log, reserves)
    if stats["realized_pnl_usd"]:
        paper_mod.record_daily_pnl(pf, stats["realized_pnl_usd"])
    halts = paper_mod.check_circuit_breakers(pf, prices)
    pf["halted"] = bool(halts)
    pf["halt_reason"] = "; ".join(halts) if halts else None

    opened = {"opened": 0, "skipped": []}
    if not halts:
        cands = [t for t in report["tokens"] if t["verdict"] == "BUY"]
        # filter out candidates whose pool has drained since the screen
        # (pool_detail was fetched above for the price refresh)
        pool_tvl = {a: d["reserve_usd"] for a, d in pool_detail.items()}
        live_cands = []
        for t in cands:
            tvl = pool_tvl.get(t.get("pool_address"))
            if tvl is not None and tvl < paper_mod.DRAIN_TVL_USD:
                opened["skipped"].append(
                    (t["symbol"], f"pool drained since screen (TVL ${tvl:,.2f})"))
            else:
                live_cands.append(t)
        opened2 = paper_mod.open_positions(pf, live_cands, prices, account_usd)
        opened["opened"] = opened2["opened"]
        opened["skipped"].extend(opened2["skipped"])
    else:
        print("HALTED — no new paper buys: " + "; ".join(halts))

    paper_mod.save_portfolio(PORTFOLIO_PATH, pf)
    ps = paper_mod.summary(pf, prices)
    report_mod.render_dashboard(report, ps, DASHBOARD_PATH)
    report_mod.render_paper(ps, pf["positions"], pf["trades"], PAPER_PATH)

    print("LongTail Scout — paper trading (simulated, no real funds)")
    print(f"Exits applied: {stats['exits']}  |  realized P&L this run: ${stats['realized_pnl_usd']:+,.2f}")
    print(f"New positions opened: {opened['opened']}")
    for sym, why in opened["skipped"]:
        print(f"  skipped {sym}: {why}")
    print(f"\nEquity: ${ps['equity_usd']:,.2f} ({ps['total_return_pct']:+.2f}%)  |  "
          f"cash ${ps['cash_usd']:,.2f}  |  open {ps['open_positions']}  |  trades {ps['total_trades']}")
    print(f"Portfolio: {PORTFOLIO_PATH}")
    print(f"Paper view: {PAPER_PATH}")
    return 0


# ------------------------------------------------------------ dashboard
def cmd_dashboard(env: dict) -> int:
    account_usd = float(env.get("PAPER_ACCOUNT_USD", "1000"))
    if not os.path.exists(REPORT_PATH):
        print("No report found — run `python3 agent.py screen` first.")
        return 1
    with open(REPORT_PATH, encoding="utf-8") as f:
        report = json.load(f)
    pf = paper_mod.load_portfolio(PORTFOLIO_PATH, account_usd)
    ps = paper_mod.summary(pf, {})
    report_mod.render_dashboard(report, ps, DASHBOARD_PATH)
    report_mod.render_paper(ps, pf["positions"], pf["trades"], PAPER_PATH)
    print(f"Dashboard: {DASHBOARD_PATH}")
    print(f"Paper view: {PAPER_PATH}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="agent.py", description="LongTail Scout — Solana long-tail token agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ping")
    sp = sub.add_parser("screen")
    sp.add_argument("--limit", type=int, default=20)
    ap2 = sub.add_parser("analyze")
    ap2.add_argument("mint")
    sub.add_parser("paper")
    sub.add_parser("dashboard")
    args = ap.parse_args()
    env = load_env()
    try:
        if args.cmd == "ping":
            return cmd_ping(env)
        if args.cmd == "screen":
            return cmd_screen(env, args.limit)
        if args.cmd == "analyze":
            return cmd_analyze(env, args.mint)
        if args.cmd == "paper":
            return cmd_paper(env)
        if args.cmd == "dashboard":
            return cmd_dashboard(env)
    except CoinGeckoError as e:
        print(f"CoinGecko error: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 — surface any failure plainly
        print(f"Error: {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
