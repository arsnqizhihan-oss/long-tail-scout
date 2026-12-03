# LongTail Scout

A CoinGecko-data AI agent for Solana long-tail tokens — built for the
**Superteam × CoinGecko Long Tail Hackathon, AI Agents track**.

It watches the newest Solana pools, screens them with a transparent
risk framework, and gives traceable position advice. Every number it
reports is tagged with its source (CoinGecko or Solana RPC) — nothing
is invented. A paper-trading simulator runs the same rules with fake
money so the advice can be tested without risking anything real.

**No real funds. No real trades. No wallet keys. Paper trading only.**

## What it does

```
CoinGecko Pro (new pools, prices, volumes)
        │   + Solana RPC (token supply, top-10 holders)
        ▼
┌─────────────────────────────┐
│  Screen: 60 newest pools    │  two-pass: CoinGecko-only score,
│  → 8 enriched with on-chain │  then RPC-enrich the top 8
│     data                    │
├─────────────────────────────┤
│  Score 0–100 (5 dimensions) │  volatility · liquidity · pool
│  Grade A+–F, verdict         │  health · concentration · maturity
│  BUY / WATCH / AVOID         │
├─────────────────────────────┤
│  Position advice            │  fixed-fractional sizing, capped by
│  (paper sizes only)         │  pool TVL and grade — binding
│                             │  constraint named every time
├─────────────────────────────┤
│  Paper portfolio            │  stop -20%, take-profit ladder 2x/3x/5x,
│  ($1,000 simulated)         │  72h max hold, rug exit, circuit breakers
└─────────────────────────────┘
        │
        ▼
  data/report.json  ·  data/dashboard.html  ·  data/paper.html
```

## Quick start

```bash
# 1. Python 3.10+ — no third-party dependencies (stdlib only)
python3 --version

# 2. Copy the env template and add your CoinGecko Pro API key
cp .env.example .env
# edit .env: COINGECKO_API_KEY=your-key-here
# (Analyst plan keys from the hackathon API form work; free plan works too,
#  with lower rate limits. Never commit .env — it is gitignored.)

# 3. Verify connectivity
python3 agent.py ping

# 4. Screen the newest Solana pools
python3 agent.py screen

# 5. Deep-dive one token by mint address
python3 agent.py analyze <mint-address>

# 6. Run the paper-trading rules on the latest screen
python3 agent.py paper

# 7. Regenerate the HTML views from the last report
python3 agent.py dashboard
```

Outputs land in `data/` (gitignored, regenerated each run):

| File | Contents |
| --- | --- |
| `data/report.json` | Full screen result: every scored token, dimensions, reasons, flags, advice, sources |
| `data/dashboard.html` | Self-contained screening dashboard (open in any browser, no server needed) |
| `data/paper.html` | Paper portfolio view: open positions, trade log, equity |
| `data/portfolio.json` | Paper portfolio state (persists between `paper` runs) |

## Screenshots

CLI screen + paper run (real output from the 2026-12-03 verification run):

![CLI screen and paper run](docs/screenshots/cli.png)

Screening dashboard (scores, dimension breakdowns, established movers, paper summary):

![Screening dashboard](docs/screenshots/dashboard.png)

Paper portfolio (open positions, trade log — including two rug exits, see below):

![Paper portfolio](docs/screenshots/paper.png)

## How CoinGecko data is used

CoinGecko Pro API (`https://pro-api.coingecko.com/api/v3`,
header `x-cg-pro-api-key`) is the core data source — the product does
not work without it:

| Endpoint | Used for |
| --- | --- |
| `GET /ping` | Health check (`agent.py ping`) |
| `GET /simple/price?ids=solana` | SOL price in USD (position sizing) |
| `GET /onchain/networks/solana/new_pools` | Discovery — the newest pools, 3 pages × 20 (long-tail candidates) |
| `GET /onchain/networks/solana/trending_pools` | Reference list of established movers (shown for context only, never scored or traded) |
| `GET /onchain/networks/solana/tokens/multi/{mints}` | Graduation check: whether a token has a Raydium / PumpSwap / Meteora / Orca pool |
| `GET /onchain/networks/solana/tokens/{mint}/pools` | `analyze`: the token's pools, most liquid first |
| `GET /onchain/networks/solana/pools/multi/{pools}` | Paper-trade refresh: current price + TVL per pool |

Attribution is shown on the dashboard, per the CoinGecko API terms.
No data is cached, resold, or modified — prices, volumes, pool ages
and transaction counts are reported as returned, with the source
named next to each figure.

## How Solana is used

Solana mainnet JSON-RPC (`https://api.mainnet-beta.solana.com`,
public endpoint, no key) provides the on-chain half of the analysis:

| RPC method | Used for |
| --- | --- |
| `getSlot` | Health check (`agent.py ping`) |
| `getTokenSupply` | Total supply → estimated market cap = price (CoinGecko) × supply (RPC). Used because CoinGecko's `market_cap_usd` is `null` for most brand-new pools |
| `getTokenLargestAccounts` | Top-10 holders as % of supply → concentration dimension. **Known limitation:** the public endpoint rate-limits this method hard (HTTP/JSON-RPC 429). The agent retries with backoff, caches results for 1h, and — when holder data is unavailable — falls back to a *disclosed* proxy: unique 24h traders as a distribution signal, capped at 10/20, never higher. The dashboard says so in plain text |

Graduation detection is Solana-native too: a pump.fun token is only
"graduated" when it has a real AMM pool (Raydium / PumpSwap /
Meteora / Orca). Launchpad pools (pump.fun, bags-fm, …) are bonding
curves, not graduation — only ~1.4% of pump.fun tokens ever graduate,
so graduation is a meaningful survival signal.

**No wallet, no signing, no transactions.** The agent only *reads*
on-chain data. There is no way for it to move real funds.

## The risk framework

Adapted from the trading skills in this repo's lineage
(risk scoring, position sizing, risk management, pump.fun mechanics,
DEX pool analysis) into five scored dimensions, 20 points each:

| Dimension | What it measures |
| --- | --- |
| **Volatility** | 24h price move. A pool < 1h old has *no* price history — scored as unknown (8/20), never as "calm" |
| **Liquidity** | TVL + 24h volume. TVL < $500 rejects the token outright; volume/TVL > 10 flags suspected wash trading |
| **Pool health** | Pool age + unique traders + venue. Graduated tokens get an age floor (graduation itself is survival evidence) |
| **Concentration** | Top-10 holders % of supply (RPC), or the disclosed trader-diversity proxy when the RPC refuses |
| **Maturity** | Graduated to a DEX (18), small-cap bands, or pump.fun bonding-curve fill % (very early = 4) |

Grades: A+ ≥ 85, A ≥ 70, B ≥ 55, C ≥ 40, D ≥ 25, F below.
**Paper candidate gates (all must hold):** score ≥ 50, TVL ≥ $2,000,
24h volume ≥ $1,000, top-10 holders ≤ 50%. C-grade candidates trade
at minimum size only (0.5% account risk); D/F never trade.

**Position sizing** (per trade, $1,000 paper account): the smallest of
fixed-fractional sizing (risk % by grade ÷ 20% stop), 2% of pool TVL
per trade, 5% of pool TVL per position, and the grade cap
(A+ 10% · A 7.5% · B 5% · C 2.5%). The binding constraint is printed
with every recommendation. Take-profit ladder: sell 1/3 at 2x, 1/3 at
3x, the rest at 5x. Stop-loss −20%. Max hold 72h.

**Exits — including the rug exit.** If a pool's TVL falls under $500
the position is closed at **$0**: there is no liquidity left to sell
into, so a paper position in a rugged token is worth nothing. This is
not a theoretical rule — it fired in the first live run (below).

**Circuit breakers:** daily loss −4% halts new buys for the day;
drawdown −20% from peak equity halts new buys until reset. Max 5
concurrent positions, max 50% of the account deployed.

**Red flags surfaced, not hidden:** hidden Unicode control characters
in a symbol/name (e.g. U+202E right-to-left override, a known
impersonation trick) are stripped for display *and* flagged as a
warning; a 24h drop > 50% is flagged as catching a falling knife.

## Verified live run — 2026-12-03

Run against the live CoinGecko Pro API and Solana mainnet (SOL
$67.84, RPC slot 476,874,381):

- **Screen:** 60 new pools fetched, 55 passed the pre-filter, 8
  enriched with on-chain data. 3 paper candidates (SFC 61/B,
  雪球 59/B, 英伟达 58/B), 2 WATCH, 3 AVOID.
- **Paper:** 3 positions opened at $50 each ($150 deployed, 15%).
- **Six minutes later, the rug exit fired twice:** the SFC and 雪球
  pools had their liquidity pulled to **$0.00** (confirmed
  independently on DexScreener). Both paper positions were closed at
  $0 (−$50 each). Realized P&L −$100, equity $905.57 (−9.44%).
- **Circuit breaker worked:** the −4% daily-loss limit halted all
  new paper buys for the rest of the day. One position (英伟达)
  remained open.

That is the honest outcome of screening minutes-old long-tail tokens:
the agent does not prevent rugs — it sizes them small, detects them
fast, and stops trading after them. The `analyze` command on SFC
afterwards correctly reports `REJECT: TVL under $500`.

## Limitations (stated plainly)

- **Top-10 holder data is often unavailable.** The public Solana RPC
  endpoint rate-limits `getTokenLargestAccounts` aggressively. The
  agent retries, caches, and falls back to the disclosed
  trader-diversity proxy (capped at 10/20). With a private RPC
  endpoint (`SOLANA_RPC_URL` in `.env`) the real holder data works.
- **New-pool data moves fast.** A token scored at 14:35 can be rugged
  by 14:47 — the screen is a snapshot, and `paper` re-checks TVL
  before opening anything.
- **Market cap is estimated** for new tokens (price × on-chain total
  supply) because CoinGecko reports `market_cap_usd: null` for most
  fresh pools. It is labeled "estimated" wherever shown.
- **No demo video yet** — one is planned (≤ 3 min) for the submission.

## Project structure

```
agent.py                  CLI: ping / screen / analyze / paper / dashboard
longtail/
  __init__.py
  coingecko.py            CoinGecko Pro client (urllib, 429 retry, Unicode sanitizer)
  solana.py               Solana JSON-RPC client (429 retry, 1h disk cache)
  scoring.py              5-dimension risk score, grades, verdicts, position sizing
  paper.py                Paper portfolio: entries, exits, rug exit, circuit breakers
  report.py               JSON report + self-contained HTML dashboard / paper view
data/                     Runtime outputs (gitignored)
docs/screenshots/         dashboard.png, paper.png, cli.png
.env.example              Variable names only — never put a real key here
```

## Safety

- Paper trading only. The code contains no wallet, no private key,
  no signing, and no transaction submission.
- `.env` (your real API key) is gitignored. `.env.example` contains
  a placeholder only. Never paste a key into a README, doc,
  screenshot, or log.
- Research only — not financial advice.

## Hackathon

Superteam × CoinGecko **Long Tail Hackathon**, AI Agents track.
Submission deadline 2026-12-15 23:59 UTC; results 2026-12-22.
