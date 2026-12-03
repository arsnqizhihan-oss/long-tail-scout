"""LongTail Scout — CoinGecko-data AI agent for Solana long-tail tokens.

Screens newly listed / trending Solana pools from CoinGecko, enriches them
with on-chain data from Solana RPC, scores them with the risk framework from
the installed trading skills (crypto-risk, position-sizing, risk-management,
pumpfun-mechanics, dex-pool-analysis), and gives traceable position advice.
Paper trading only — no real funds, no real trades.

Usage:
    python3 agent.py ping                     # verify CoinGecko key + Solana RPC
    python3 agent.py screen [--limit N]       # discover, score, advise
    python3 agent.py analyze <mint>           # deep dive on one token
    python3 agent.py paper [--account USD]    # run paper-trade rules on latest screen
    python3 agent.py dashboard                # regenerate HTML views from last report

Config: copy .env.example to .env and set COINGECKO_API_KEY.
Python 3.10+ standard library only — no third-party dependencies.
"""

__version__ = "0.1.0"
