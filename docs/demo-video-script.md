# LongTail Scout — demo video narration script

Video: `docs/demo-video.mp4` (1280×720, MP4, under 3:00).
Voice: English, single narrator. All numbers on screen are real outputs from
live runs of `agent.py` — nothing invented.

## Scene 1 — Title (0:00)

> LongTail Scout. A CoinGecko-data agent for Solana long-tail tokens.
> Built for the Superteam and CoinGecko Long Tail Hackathon.

## Scene 2 — Live screen, fresh run (2026-12-03 15:05 CST)

On screen: real terminal output of `python3 agent.py ping` and
`python3 agent.py screen` — SOL $67.51, 60 new pools fetched, 43 passed
the pre-filter, 8 enriched with on-chain data, 5 paper candidates.
Top pick EYEG 62/100, grade B, verdict BUY, $50 paper size; then
Snowball 59/B, PQC 57/B, Omni 57/B, NEX AI 56/B. Dashboard screening
table (verified run) as second shot.

> It watches the newest Solana pools, live. One command screens sixty
> new pools: forty-three pass the pre-filter, and eight get enriched
> with on-chain data from Solana RPC. Five candidates pass the gates.
> The top pick, EYEG, scores sixty-two out of one hundred, grade B,
> verdict buy, with a fifty-dollar paper position. Every screen also
> lands on a dashboard — each score, each dimension, each source, on
> one page.

## Scene 3 — Risk scoring: the deep dive catches a live rug

On screen: real terminal output of `python3 agent.py analyze` on EYEG
(twice confirmed, minutes after the screen): price $0.116256, TVL
$0.094, risk score 48.0/100, grade C, verdict AVOID — volatility 8/20,
liquidity 0/20, pool health 12/20, concentration 10/20, maturity 18/20.
REJECT: TVL under $500. Paper position $0. Second shot: SFC detail
card from the dashboard (verified run) showing the same 5-dimension
framework.

> But a screen is only a snapshot. Minutes later, the deep dive on the
> top pick tells a different story. Its liquidity is gone — nine cents
> left in the pool. The score drops to forty-eight, grade C, verdict
> avoid. Liquidity: zero out of twenty. The agent rejects it: TVL under
> five hundred dollars. No position, no loss. Re-checking before you
> trade — that is the whole point.

## Scene 4 — Paper trading: the verified run (2026-12-03 14:35–14:57 CST)

On screen: the real paper-portfolio view — equity $905.57, cash
$850.00, total return −9.44%, realized P&L −$100.00, one open position
(NVIDIA, entry $1.46e-05, $50). Trade log: BUY SFC $50, BUY Snowball
$50, BUY NVIDIA $50 at 06:51:58 UTC; SELL Snowball $0 (−$50.00) and
SELL SFC $0 (−$50.00) at 06:57:06 UTC — "liquidity drained — pool TVL
$0.00, position un-exitable". The −4% daily-loss circuit breaker halted
new buys for the day.

> Here is what happened in the first verified live run. Three
> fifty-dollar paper positions opened. Six minutes later, two pools had
> their liquidity pulled to zero — SFC and Snowball — both closed at
> zero, minus a hundred dollars. The daily-loss circuit breaker then
> halted all new buys for the day. Equity: nine hundred five dollars,
> down nine point four percent. The agent does not prevent rugs. It
> sizes them small, detects them fast, and stops trading after them.
> One position stayed open.

## Scene 5 — Close

On screen: repo link https://github.com/arsnqizhihan-oss/long-tail-scout,
data sources (CoinGecko Pro API, Solana mainnet RPC), "Paper trading
only — no real funds".

> LongTail Scout. Open source at github dot com slash arsnqizhihan-oss
> slash long-tail-scout. Data from the CoinGecko Pro API and Solana
> mainnet RPC. Paper trading only. No real funds, ever.

## Facts check (all verifiable in the repo)

- Fresh screen (2026-12-03 15:05 CST): SOL $67.51; 60 new pools, 20
  trending; 43 passed pre-filter; 8 enriched; 5 candidates
  (EYEG 62/B, Snowball 59/B, PQC 57/B, Omni 57/B, NEX AI 56/B).
- Fresh analyze on EYEG (twice, ~15:07 CST): TVL $0.094, score 48.0,
  grade C, AVOID, REJECT: TVL under $500. Screen minutes earlier had
  scored the same token 61.5/B on TVL $83,894 — the pool drained in
  between. Both reads agree.
- Verified run (2026-12-03 14:35 CST, see README): 60 pools, 55
  passed, 8 enriched, 3 candidates (SFC 61/B, Snowball 59/B,
  NVIDIA 58/B); 3 × $50 paper positions; SFC and Snowball rugged to
  $0 TVL within ~6 minutes (confirmed on DexScreener); realized
  −$100; equity $905.57 (−9.44%); circuit breaker halted new buys.
- No API key, password, or .env content appears in any frame, caption,
  or narration. All footage is real output of the agent or real
  screenshots of its dashboard/paper views.
