"""Risk scoring + position sizing.

Adapted from the installed trading skills:
- crypto-risk: composite Risk Score 0-100 (higher = safer), 5 dimensions x 20,
  grade bands A+..F, risk-per-trade and max-position caps by grade.
- dex-pool-analysis: pool health (TVL, volume efficiency V/TVL, age, tx
  activity), red-flag thresholds.
- pumpfun-mechanics: graduation at ~85 SOL real reserves / ~$69K market cap;
  fill % = market cap / graduation threshold.
- position-sizing: sizing ladder = min(fixed-fractional, liquidity caps,
  grade cap); max single trade 2% of pool liquidity, max position 5%.
- risk-management: max 5 concurrent positions, 50% max deployed,
  daily loss limit -4%, drawdown halt -20%, PumpFun 2x/3x/5x partial exits.

Adaptations (disclosed, not hidden): the skill's smart-contract-audit and
regulatory dimensions cannot be measured from public market/on-chain data,
so they are replaced by two measurable dimensions — pool health and
maturity/graduation — keeping the 0-100 scale and grade bands intact.
Every score component records which data it came from.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

# -- constants from the skills ------------------------------------------
GRADUATION_MCAP_USD = 69_000.0   # pump.fun -> Raydium/PumpSwap migration
GRADUATION_SOL = 85.0            # real SOL reserves at graduation

GRADE_BANDS = [(85, "A+"), (70, "A"), (55, "B"), (40, "C"), (25, "D"), (0, "F")]

# risk % of account per trade, by grade (crypto-risk skill)
RISK_PCT = {"A+": 0.02, "A": 0.015, "B": 0.01, "C": 0.005, "D": 0.0025, "F": 0.001}
# hard cap on a single position, % of account (crypto-risk skill)
MAX_POS_PCT = {"A+": 0.25, "A": 0.15, "B": 0.10, "C": 0.05, "D": 0.02, "F": 0.01}

STOP_LOSS_PCT = 0.20      # 20% stop for long-tail tokens (fixed-fractional base)
TAKE_PROFITS = [2.0, 3.0, 5.0]  # sell 1/3 at 2x, 1/3 at 3x, rest at 5x
MAX_HOLD_HOURS = 72       # time exit: close within 72h if no move

# screening gates for a paper-trade candidate
# (C grade allowed at minimum size — the skill caps C at 0.5% risk/trade;
#  D/F never trade. Hard gates on TVL / volume / concentration still apply.)
MIN_TVL_CANDIDATE = 2_000.0
MIN_VOL24_CANDIDATE = 1_000.0
MAX_TOP10_CANDIDATE = 50.0
MIN_SCORE_CANDIDATE = 50


def grade_for(score: float) -> str:
    for threshold, grade in GRADE_BANDS:
        if score >= threshold:
            return grade
    return "F"


def _clamp(x: float, lo: float = 0.0, hi: float = 20.0) -> float:
    return max(lo, min(hi, x))


def _age_hours(pool_created_at: str | None) -> float | None:
    if not pool_created_at:
        return None
    try:
        created = datetime.fromisoformat(pool_created_at.replace("Z", "+00:00"))
        return max(0.0, (datetime.now(timezone.utc) - created).total_seconds() / 3600)
    except ValueError:
        return None


# -- dimension scorers (each 0-20, higher = safer) -----------------------
def score_volatility(price_change_h24: float | None, price_change_h1: float | None,
                     age_hours: float | None = None) -> tuple[float, str]:
    """h24 move magnitude as a realized-volatility proxy.

    A pool minutes old has NO price history — that is unknown volatility,
    not low volatility, so it scores low, not high.
    """
    if age_hours is not None and age_hours < 1:
        return 8.0, "pool <1h old — no meaningful price history yet, volatility unknown"
    if price_change_h24 is None:
        return 8.0, "no 24h price history yet — neutral"
    move = abs(price_change_h24)
    if move < 10:
        s, why = 18.0, f"24h move {price_change_h24:+.1f}% — calm for a long-tail token"
    elif move < 25:
        s, why = 14.0, f"24h move {price_change_h24:+.1f}% — moderate"
    elif move < 50:
        s, why = 10.0, f"24h move {price_change_h24:+.1f}% — high"
    elif move < 100:
        s, why = 6.0, f"24h move {price_change_h24:+.1f}% — extreme"
    else:
        s, why = 2.0, f"24h move {price_change_h24:+.1f}% — violent, likely pump/dump"
    if age_hours is not None and age_hours < 6:
        # limited history — cap the score, we have barely seen this token trade
        s = min(s, 14.0)
        why += " (history <6h — capped)"
    return s, why


def score_liquidity(reserve_usd: float, volume_h24_usd: float) -> tuple[float, str]:
    """TVL + 24h volume + volume/TVL efficiency (dex-pool-analysis bands)."""
    tvl = reserve_usd or 0.0
    vol = volume_h24_usd or 0.0
    if tvl < 1_000:
        base, why = 3.0, f"TVL ${tvl:,.0f} — too thin to exit safely"
    elif tvl < 10_000:
        base, why = 7.0, f"TVL ${tvl:,.0f} — thin"
    elif tvl < 50_000:
        base, why = 11.0, f"TVL ${tvl:,.0f} — workable"
    elif tvl < 250_000:
        base, why = 15.0, f"TVL ${tvl:,.0f} — solid"
    else:
        base, why = 18.0, f"TVL ${tvl:,.0f} — deep"
    v_tvl = vol / tvl if tvl > 0 else 0.0
    adj = 0.0
    if v_tvl > 10:
        adj, why = -5.0, why + f"; V/TVL {v_tvl:.1f} — wash-trading suspected"
    elif v_tvl > 5:
        adj, why = -2.0, why + f"; V/TVL {v_tvl:.1f} — very hot, possible bot activity"
    elif 0.5 <= v_tvl <= 3.0:
        adj = 2.0
    elif v_tvl < 0.05 and vol == 0:
        adj, why = -5.0, why + "; zero 24h volume — dead pool"
    return _clamp(base + adj), why


def score_pool_health(age_hours: float | None, txns_h24: dict, dex: str,
                      graduated: bool = False) -> tuple[float, str]:
    """Age + trading activity + venue (dex-pool-analysis health components).

    A graduated token has by definition survived the bonding curve
    (~85 SOL / ~$69K of buying — only ~1.4% of pump.fun tokens ever do),
    so its age floor is the 6-24h band even if the new DEX pool itself
    was created minutes ago (migration).
    """
    if age_hours is None:
        age_s, age_why = 6.0, "pool age unknown"
    elif age_hours < 1:
        age_s, age_why = 2.0, f"pool age {age_hours:.1f}h — minutes old, rug risk highest"
    elif age_hours < 6:
        age_s, age_why = 6.0, f"pool age {age_hours:.1f}h — very new"
    elif age_hours < 24:
        age_s, age_why = 10.0, f"pool age {age_hours:.1f}h — survived day one"
    elif age_hours < 72:
        age_s, age_why = 14.0, f"pool age {age_hours:.1f}h — a few days old"
    else:
        age_s, age_why = 18.0, f"pool age {age_hours:.0f}h — established for a long-tail token"
    if graduated and age_s < 10.0:
        age_s, age_why = 10.0, age_why + " (graduated — age floored at 6-24h band)"
    traders = (txns_h24 or {}).get("buyers", 0) + (txns_h24 or {}).get("sellers", 0)
    if traders >= 50:
        act_s, act_why = 2.0, f"{traders} unique traders in 24h — genuinely traded"
    elif traders >= 10:
        act_s, act_why = 1.0, f"{traders} unique traders in 24h"
    elif traders > 0:
        act_s, act_why = 0.0, f"only {traders} unique traders in 24h — thin interest"
    else:
        act_s, act_why = -2.0, "no traders in 24h"
    venue_note = "pump.fun bonding curve" if dex == "pump-fun" else f"DEX: {dex or 'unknown'}"
    return _clamp(age_s + act_s), f"{age_why}; {act_why}; {venue_note}"


def score_concentration(top10_pct: float | None, unique_traders: int = 0) -> tuple[float, str]:
    """Top-10 holders as % of supply, from Solana RPC largest accounts.

    When the public RPC refuses holder data (it rate-limits this method
    heavily), fall back to a disclosed proxy: unique 24h traders as a
    distribution signal — capped at 10/20, never higher, because without
    real holder data we cannot claim the supply is well distributed.
    """
    if top10_pct is None:
        # Skill rule: when in doubt, score the risk higher (lower safety score).
        bonus = min(5.0, unique_traders / 20.0)
        return (5.0 + bonus), (
            "holder data unavailable from RPC — conservative proxy from "
            f"{unique_traders} unique 24h traders (max 10/20 without real holder data)"
        )
    if top10_pct < 15:
        return 19.0, f"top 10 hold {top10_pct:.1f}% — well distributed"
    if top10_pct < 30:
        return 16.0, f"top 10 hold {top10_pct:.1f}% — reasonable"
    if top10_pct < 50:
        return 12.0, f"top 10 hold {top10_pct:.1f}% — concentrated"
    if top10_pct < 70:
        return 7.0, f"top 10 hold {top10_pct:.1f}% — whale-dominated"
    return 3.0, f"top 10 hold {top10_pct:.1f}% — extreme concentration, dump risk"


def score_maturity(dex: str, mcap_usd: float | None, graduated: bool,
                   age_hours: float | None) -> tuple[float, str]:
    """Bonding-curve fill / graduation stage (pumpfun-mechanics)."""
    if graduated:
        return 18.0, "graduated to a DEX pool — past the bonding curve"
    if dex == "pump-fun":
        if mcap_usd:
            fill = min(100.0, mcap_usd / GRADUATION_MCAP_USD * 100)
            if fill < 25:
                return 4.0, f"bonding curve ~{fill:.0f}% filled (est. from mcap) — very early"
            if fill < 60:
                return 8.0, f"bonding curve ~{fill:.0f}% filled (est. from mcap)"
            if fill < 90:
                return 12.0, f"bonding curve ~{fill:.0f}% filled (est. from mcap) — near graduation"
            return 16.0, f"bonding curve ~{fill:.0f}% filled (est. from mcap) — about to graduate"
        return 6.0, "pump.fun token, market cap unknown — early stage"
    if mcap_usd:
        if mcap_usd < 50_000:
            return 6.0, f"market cap ${mcap_usd:,.0f} — micro-cap"
        if mcap_usd < 500_000:
            return 12.0, f"market cap ${mcap_usd:,.0f} — small-cap"
        return 16.0, f"market cap ${mcap_usd:,.0f} — established long-tail"
    return 8.0, "maturity unclear — neutral"


# -- composite -----------------------------------------------------------
def score_token(pool: dict, rpc: dict, graduated: bool) -> dict:
    """Score one token. `rpc` = {'supply': float|None, 'top10_pct': float|None}."""
    age = _age_hours(pool.get("pool_created_at"))
    mcap = pool.get("mcap_usd")
    if mcap is None and pool.get("price_usd") and rpc.get("supply"):
        mcap = pool["price_usd"] * rpc["supply"]
        mcap_source = "estimated: price (coingecko) x total supply (solana-rpc)"
    elif mcap is not None:
        mcap_source = "coingecko"
    else:
        mcap_source = None

    dims = {}
    txns = pool.get("txns_h24") or {}
    traders = txns.get("buyers", 0) + txns.get("sellers", 0)
    dims["volatility"], w_vol = score_volatility(
        pool.get("price_change_h24"), pool.get("price_change_h1"), age)
    dims["liquidity"], w_liq = score_liquidity(pool.get("reserve_usd") or 0, pool.get("volume_h24_usd") or 0)
    dims["pool_health"], w_health = score_pool_health(age, pool.get("txns_h24") or {}, pool.get("dex"), graduated)
    dims["concentration"], w_conc = score_concentration(rpc.get("top10_pct"), traders)
    dims["maturity"], w_mat = score_maturity(pool.get("dex"), mcap, graduated, age)

    total = round(sum(dims.values()), 1)
    grade = grade_for(total)

    flags: list[str] = []
    if (pool.get("reserve_usd") or 0) < 500:
        flags.append("REJECT: TVL under $500 — cannot exit a position safely")
    if (rpc.get("top10_pct") or 0) > 80:
        flags.append("REJECT: top 10 hold >80% — extreme dump risk")
    if (pool.get("volume_h24_usd") or 0) == 0 and (age or 0) > 6:
        flags.append("REJECT: zero 24h volume on a pool older than 6h — dead pool")
    if (pool.get("price_change_h24") or 0) <= -50:
        flags.append("WARNING: down >50% in 24h — catching a falling knife")
    if pool.get("has_hidden_unicode"):
        flags.append("WARNING: symbol/name contains hidden Unicode control characters "
                     "(e.g. right-to-left override) — possible impersonation/scam")

    if flags and any(f.startswith("REJECT") for f in flags):
        verdict = "AVOID"
    elif total >= MIN_SCORE_CANDIDATE and (pool.get("reserve_usd") or 0) >= MIN_TVL_CANDIDATE \
            and (pool.get("volume_h24_usd") or 0) >= MIN_VOL24_CANDIDATE \
            and (rpc.get("top10_pct") is None or rpc.get("top10_pct") <= MAX_TOP10_CANDIDATE):
        verdict = "BUY"
    elif total >= 40:
        verdict = "WATCH"
    else:
        verdict = "AVOID"

    fill_pct = None
    if pool.get("dex") == "pump-fun" and mcap:
        fill_pct = round(min(100.0, mcap / GRADUATION_MCAP_USD * 100), 1)

    return {
        "score": total,
        "grade": grade,
        "dims": {k: round(v, 1) for k, v in dims.items()},
        "why": {
            "volatility": w_vol, "liquidity": w_liq, "pool_health": w_health,
            "concentration": w_conc, "maturity": w_mat,
        },
        "flags": flags,
        "verdict": verdict,
        "age_hours": round(age, 2) if age is not None else None,
        "mcap_usd": round(mcap, 2) if mcap else None,
        "mcap_source": mcap_source,
        "graduated": graduated,
        "graduation_fill_pct": fill_pct,
    }


# -- position sizing (position-sizing skill ladder) -----------------------
def position_size(account_usd: float, grade: str, entry_price_usd: float,
                  tvl_usd: float, sol_price_usd: float) -> dict:
    """Return paper-trade sizing: min(fixed-fractional, liquidity, grade cap).

    All paper money. No real funds move.
    """
    risk_pct = RISK_PCT.get(grade, 0.001)
    risk_usd = round(account_usd * risk_pct, 2)
    # fixed fractional: risk_amount / stop distance (20% stop)
    ff_size = risk_usd / STOP_LOSS_PCT if STOP_LOSS_PCT else 0.0
    # liquidity caps: single trade <= 2% of pool TVL, position <= 5% of TVL
    liq_trade_cap = (tvl_usd or 0) * 0.02
    liq_pos_cap = (tvl_usd or 0) * 0.05
    # grade hard cap on a single position
    grade_cap = account_usd * MAX_POS_PCT.get(grade, 0.01)
    size_usd = round(min(ff_size, liq_trade_cap, liq_pos_cap, grade_cap), 2)
    binding = "fixed-fractional"
    if size_usd == round(liq_trade_cap, 2):
        binding = "liquidity (2% of pool TVL)"
    elif size_usd == round(liq_pos_cap, 2):
        binding = "liquidity (5% of pool TVL)"
    elif size_usd == round(grade_cap, 2):
        binding = f"grade cap ({grade}: {MAX_POS_PCT.get(grade, 0.01) * 100:.0f}% of account)"
    units = round(size_usd / entry_price_usd, 2) if entry_price_usd else 0.0
    return {
        "account_usd": account_usd,
        "risk_pct": risk_pct,
        "risk_usd": risk_usd,
        "stop_loss_pct": STOP_LOSS_PCT,
        "stop_loss_usd": round(entry_price_usd * (1 - STOP_LOSS_PCT), 10),
        "take_profits": [{"multiple": m, "sell_fraction": 1 / 3, "price_usd": round(entry_price_usd * m, 10)}
                         for m in TAKE_PROFITS],
        "max_hold_hours": MAX_HOLD_HOURS,
        "position_usd": size_usd,
        "position_sol": round(size_usd / sol_price_usd, 4) if sol_price_usd else 0.0,
        "units": units,
        "binding_constraint": binding,
        "caps": {
            "fixed_fractional_usd": round(ff_size, 2),
            "liquidity_trade_cap_usd": round(liq_trade_cap, 2),
            "liquidity_position_cap_usd": round(liq_pos_cap, 2),
            "grade_cap_usd": round(grade_cap, 2),
        },
    }
