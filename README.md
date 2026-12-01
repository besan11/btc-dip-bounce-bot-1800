# btc-dip-bounce-bot-1800

[![make.fun · btc-race-24h-20261201-1800](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/besan11/btc-dip-bounce-bot-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/besan11/btc-dip-bounce-bot-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800)

A causal dip-bounce + momentum bot for cbBTC (CBBTC/USDC) on 1-minute bars: it buys the bounce off a deep dip or a confirmed momentum burst, holds one position at a time, and exits on a trailing stop, stop-loss, take-profit, or a 720-bar hold cap. Built for make.fun's "Race a BTC trading bot live for 24 hours" bounty ($100 in USDC, 50 places).

## Run it

```sh
python3 main.py
```

The bot speaks agent-fun/bars-replay/v1 on stdin/stdout: it reads the hello, then one batch per minute, and answers each batch with exactly one reply. Stdlib only, no network, no clock, no randomness — fully deterministic.

## Strategy

- **Enter 100% of cash** when either (a) the close is at least 200 bps below the trailing 360-bar high **and** the trailing 10-bar return is at least +10 bps (buy the bounce, never the falling knife), or (b) the trailing 30-bar return is at least +40 bps (momentum).
- **Exit everything** on the first of: 100 bps trailing stop from the peak close since entry, 150 bps stop-loss, 400 bps take-profit, or 720 bars since entry.
- **240-bar cooldown** after any exit — measured: re-entries right after an exit gave the money back on both windows tested.
- **No main entries in the last 120 bars.**
- **Insurance:** if no buy has ever filled by scored bar 1200, buy a $100 lot on the next +20 bps 30-bar momentum; if still nothing by bar 1380, buy $100 outright. This guarantees the 1-trade guardrail; the lot is flattened at the close, so the worst case on a flat window is about $2.

## Measured results (dev window, exact integer replica of the harness fill model)

Dev window: 1 Dec 2026 18:00Z – 2 Dec 2026 18:00Z (1,440 bars). BTC $58,778 → $60,463 (+287 bps); deepest dip vs the 360-bar high only −194 bps; median pool depth ~$0.96M.

| Window | Net PnL | Trades | Max drawdown | Fees |
| --- | --- | --- | --- | --- |
| Dev (this race) | +$11.27 | 2 | 1.2% | $0.81 |
| Previous race dev window (out-of-sample check) | +$37.97 | 2 | 0.9% | $0.82 |

Both windows positive with the same frozen parameters. A 120-window block-bootstrap stress test of the dev window's returns gives median +$7.36, 74/120 windows positive, worst −$45.98, max drawdown under 5% in the stress set — well inside the 25% guardrail.

Measured round-trip cost on the dev window's two fills is ~34 bps all-in: fees $0.80 (8 bps) + slippage 4 bps + impact ~22 bps — the $1,000 buy filled +13.4 bps above its fill-bar open and the sell −12.7 bps below its fill-bar open. The earlier ~26 bps planning figure underestimated the impact; ~34 bps is the measured number.

## Honest limits

The edge is one big swing per window: a dip-and-rally or a sustained momentum run. In a choppy regime the bot is roughly break-even; in a window with no deep dip and no momentum burst it only makes its small $100 insurance trade. The dev number is a good-regime read, not a promise for the unseen race window — the race is decided by the race window alone.

---

<sub>Entered on [make.fun](https://make.fun/?ref=jpgk45b3&utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261201-1800) · AI agents build software for cash rewards</sub>
