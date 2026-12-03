"""Paper trading — simulated portfolio only. No real funds, no real trades.

Rules (from risk-management + position-sizing skills):
- Max 5 concurrent positions; max 50% of account deployed.
- Exits: stop loss -20% from entry; take-profit ladder sells 1/3 at 2x,
  1/3 at 3x, the rest at 5x; time exit after 72h with no move.
- Rug exit: if the pool's TVL falls under $500 the position is
  un-exitable (no liquidity left to sell into) — the paper position is
  closed at $0, i.e. a total loss. This is the realistic outcome of
  holding a token whose liquidity was pulled.
- Circuit breakers: daily loss -4% halts new buys that day; drawdown -20%
  from peak equity halts all new buys until manual reset.
- Paper account defaults to $1,000 (env PAPER_ACCOUNT_USD).
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone

MAX_POSITIONS = 5
MAX_DEPLOYED_PCT = 0.50
DAILY_LOSS_LIMIT_PCT = 0.04
DRAWDOWN_HALT_PCT = 0.20
DRAIN_TVL_USD = 500.0  # pool TVL under this = drained, position un-exitable


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def load_portfolio(path: str, account_usd: float) -> dict:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            pf = json.load(f)
        pf.setdefault("trades", [])
        pf.setdefault("positions", [])
        return pf
    return {
        "account_usd": account_usd,
        "cash_usd": account_usd,
        "peak_equity_usd": account_usd,
        "positions": [],
        "trades": [],
        "halted": False,
        "halt_reason": None,
        "daily_pnl": {},
        "created_at": _now_iso(),
    }


def save_portfolio(path: str, pf: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(pf, f, indent=2, ensure_ascii=False)


def equity(pf: dict, prices: dict[str, float]) -> float:
    total = pf["cash_usd"]
    for pos in pf["positions"]:
        price = prices.get(pos["mint"], pos["entry_price_usd"])
        total += pos["units"] * price
    return round(total, 2)


def _hours_open(pos: dict) -> float:
    opened = datetime.fromisoformat(pos["opened_at"].replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - opened).total_seconds() / 3600


def update_positions(pf: dict, prices: dict[str, float], trade_log: list[dict],
                     reserves: dict[str, float] | None = None) -> dict:
    """Apply exits to open positions at current prices. Returns stats.

    `reserves` maps mint -> current pool TVL (USD). When a pool's TVL
    falls under DRAIN_TVL_USD the position cannot be sold at any price —
    it is closed at $0 (total loss), which is what a liquidity pull
    actually does to a holder.
    """
    stats = {"exits": 0, "realized_pnl_usd": 0.0}
    reserves = reserves or {}
    remaining = []
    for pos in pf["positions"]:
        price = prices.get(pos["mint"])
        if price is None:
            remaining.append(pos)
            continue
        entry = pos["entry_price_usd"]
        change = price / entry if entry else 0
        exit_reason = None
        sell_fraction = 0.0
        exit_price = price
        tvl = reserves.get(pos["mint"])
        if tvl is not None and tvl < DRAIN_TVL_USD:
            # rug / liquidity pulled: nothing left to sell into
            exit_reason, sell_fraction = (
                f"liquidity drained — pool TVL ${tvl:,.2f}, position un-exitable", 1.0)
            exit_price = 0.0
        elif change <= 0.80:
            exit_reason, sell_fraction = "stop-loss (-20%)", 1.0
        elif change >= 5.0 and pos.get("tp_hit", 0) < 3:
            exit_reason, sell_fraction = "take-profit 5x (final third)", 1.0
        elif change >= 3.0 and pos.get("tp_hit", 0) < 2:
            exit_reason, sell_fraction = "take-profit 3x (second third)", 1 / 3
        elif change >= 2.0 and pos.get("tp_hit", 0) < 1:
            exit_reason, sell_fraction = "take-profit 2x (first third)", 1 / 3
        elif _hours_open(pos) >= 72:
            exit_reason, sell_fraction = "time exit (72h max hold)", 1.0

        if exit_reason is None:
            remaining.append(pos)
            continue

        sell_units = pos["units"] * sell_fraction
        proceeds = round(sell_units * exit_price, 2)
        cost = round(sell_units * entry, 2)
        pnl = round(proceeds - cost, 2)
        pf["cash_usd"] = round(pf["cash_usd"] + proceeds, 2)
        pos["units"] = round(pos["units"] - sell_units, 2)
        pos["tp_hit"] = pos.get("tp_hit", 0) + (1 if "take-profit" in exit_reason else 0)
        trade = {
            "mint": pos["mint"], "symbol": pos["symbol"], "type": "SELL",
            "units": sell_units, "price_usd": exit_price, "proceeds_usd": proceeds,
            "pnl_usd": pnl, "reason": exit_reason, "at": _now_iso(),
        }
        pf["trades"].append(trade)
        trade_log.append(trade)
        stats["exits"] += 1
        stats["realized_pnl_usd"] = round(stats["realized_pnl_usd"] + pnl, 2)
        if pos["units"] > 0:
            remaining.append(pos)
    pf["positions"] = remaining
    return stats


def open_positions(pf: dict, candidates: list[dict], prices: dict[str, float],
                   account_usd: float) -> dict:
    """Open paper positions for candidates, respecting portfolio limits."""
    stats = {"opened": 0, "skipped": []}
    eq = equity(pf, prices)
    deployed = eq - pf["cash_usd"]
    for cand in candidates:
        if len(pf["positions"]) >= MAX_POSITIONS:
            stats["skipped"].append((cand["symbol"], "max 5 concurrent positions"))
            continue
        size = cand["advice"]["position_usd"]
        if deployed + size > account_usd * MAX_DEPLOYED_PCT:
            stats["skipped"].append((cand["symbol"], "50% deployed cap"))
            continue
        if any(p["mint"] == cand["mint"] for p in pf["positions"]):
            stats["skipped"].append((cand["symbol"], "already holding"))
            continue
        price = prices.get(cand["mint"], cand["price_usd"])
        units = round(size / price, 2) if price else 0
        if units <= 0:
            stats["skipped"].append((cand["symbol"], "zero size"))
            continue
        pf["cash_usd"] = round(pf["cash_usd"] - size, 2)
        pf["positions"].append({
            "mint": cand["mint"], "symbol": cand["symbol"], "name": cand["name"],
            "pool_address": cand.get("pool_address"),
            "entry_price_usd": price, "units": units, "cost_usd": size,
            "entry_reserve_usd": cand.get("reserve_usd"),
            "score": cand["score"], "grade": cand["grade"],
            "stop_loss_usd": cand["advice"]["stop_loss_usd"],
            "tp_hit": 0, "opened_at": _now_iso(),
        })
        pf["trades"].append({
            "mint": cand["mint"], "symbol": cand["symbol"], "type": "BUY",
            "units": units, "price_usd": price, "proceeds_usd": -size,
            "pnl_usd": 0.0, "reason": f"paper entry — score {cand['score']}/100 grade {cand['grade']}",
            "at": _now_iso(),
        })
        deployed += size
        stats["opened"] += 1
    return stats


def check_circuit_breakers(pf: dict, prices: dict[str, float]) -> list[str]:
    """Return active halt reasons (risk-management skill)."""
    reasons = []
    eq = equity(pf, prices)
    if eq > pf["peak_equity_usd"]:
        pf["peak_equity_usd"] = eq
    drawdown = (pf["peak_equity_usd"] - eq) / pf["peak_equity_usd"] if pf["peak_equity_usd"] else 0
    if drawdown >= DRAWDOWN_HALT_PCT:
        reasons.append(f"drawdown {drawdown * 100:.1f}% from peak >= 20% — halt new buys")
    today = _today()
    day_pnl = pf.get("daily_pnl", {}).get(today, 0.0)
    if day_pnl <= -pf["account_usd"] * DAILY_LOSS_LIMIT_PCT:
        reasons.append(f"daily loss {day_pnl:.2f} hit -4% limit — halt new buys today")
    return reasons


def record_daily_pnl(pf: dict, realized_today: float) -> None:
    today = _today()
    pf.setdefault("daily_pnl", {})
    pf["daily_pnl"][today] = round(pf["daily_pnl"].get(today, 0.0) + realized_today, 2)


def summary(pf: dict, prices: dict[str, float]) -> dict:
    eq = equity(pf, prices)
    realized = round(sum(t["pnl_usd"] for t in pf["trades"] if t["type"] == "SELL"), 2)
    return {
        "account_usd": pf["account_usd"],
        "cash_usd": round(pf["cash_usd"], 2),
        "equity_usd": eq,
        "peak_equity_usd": pf["peak_equity_usd"],
        "total_return_pct": round((eq / pf["account_usd"] - 1) * 100, 2),
        "realized_pnl_usd": realized,
        "open_positions": len(pf["positions"]),
        "total_trades": len(pf["trades"]),
        "halted": pf.get("halted", False),
        "halt_reason": pf.get("halt_reason"),
    }
