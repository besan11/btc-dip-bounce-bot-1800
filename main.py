#!/usr/bin/env python3
"""Dip-bounce + momentum bot for cbBTC (CBBTC/USDC), 1-minute bars.

Bounty: make.fun "Race a BTC trading bot live for 24 hours"
(btc-race-24h-20261201-1800). Long only, $1,000 USDC paper money,
one open position, orders fill at the next bar's open.

Strategy (causal: every decision uses only bars already closed):
  Enter 100% of cash when EITHER
    (a) the close sits at least 200 bps below the trailing 360-bar high
        AND the trailing 10-bar return is at least +10 bps
        (buy the bounce off a deep dip, never the falling knife), OR
    (b) the trailing 30-bar return is at least +40 bps (momentum).
  Exit the whole position on whichever comes first:
    100 bps trailing stop from the peak close since entry,
    150 bps stop-loss from the entry fill price,
    400 bps take-profit from the entry fill price, or
    720 bars since the entry fill.
  After any exit, wait 240 bars before the next main entry
  (measured: re-entries right after an exit gave the money back).
  No main entries in the last 120 bars of the window.
  Insurance (so the entry always makes at least one trade, which the
  guardrails require): if no buy has ever filled by scored bar 1200,
  buy a $100 lot on the next +20 bps trailing 30-bar momentum; if
  still nothing by scored bar 1380, buy $100 outright. The lot is
  flattened by the harness at the close, so the worst case is a
  couple of dollars on a flat window.

  Order sizing: every buy is clamped to the cash actually on hand and
  skipped entirely when even the $1 minimum notional does not fit.
  The harness rejects a buy above the cash left (insufficient_cash)
  and a buy below $1 (below_min_notional), and a rejected order still
  burns its client id for the run, so an unclamped lot risks missing
  the signal bar it was decided on. On the dev window this changes
  nothing: the main leg is exactly the cash and the $100 insurance
  lot is far below it; the clamp only bites when the cash on hand is
  smaller than the intended lot.

Why these numbers (measured on the published dev window, 1 Dec 18:00Z
to 2 Dec 18:00Z, with an exact integer replica of the harness fill
model, then checked on the previous race's dev window as well):
  - The dev window rose +287 bps end to end with its deepest dip only
    -194 bps vs the 360-bar high, so the dip leg is the selective one
    and the momentum leg does most of the work here.
  - Trailing 10/20/30-bar momentum in the +20..+80 bps zone has
    positive 30-bar forward returns (+10..+14 bps mean); dip-buying a
    falling price without a bounce is negative, so the dip leg waits
    for the +10 bps bounce confirmation.
  - A full-size round trip costs ~34 bps, measured on the dev
    window's two fills: the $1,000 buy filled +13.4 bps above its
    fill-bar open and the sell -12.7 bps below its fill-bar open
    (8 bps fees + 4 bps slippage + ~22 bps impact at the ~$0.88M /
    ~$0.94M depth the two fills met). The earlier ~26 bps planning
    figure underestimated the impact; the measured figure is the
    honest one. Either way every entry needs a move bigger than
    that; the 400 bps take-profit and the 720-bar hold let one
    swing pay for the trip.
  - The 240-bar cooldown and the 100 bps trailing stop were kept from
    the earlier validated build: on the previous race's dev window
    the same rules printed +$37.97 (2 trades, 0.84% max drawdown),
    reproduced exactly by the local replica.

Protocol: agent-fun/bars-replay/v1, newline-delimited JSON on
stdin/stdout. One reply per batch, echoing its seq. Stdlib only.
Deterministic: no clock, no environment, no randomness, no files.

Timing note: a fill's decided_bar is a millisecond timestamp, NOT a
bar sequence number, so entry timing is tracked from this bot's own
record of when it sent the order and when the fill was reported
(the batch seq), never from the fill's decided_bar.
"""

import json
import sys

SYMBOL = "CBBTC"

# Window length in bars (1,440 one-minute bars per the rules).
WINDOW_BARS = 1440

# Entry (all in basis points, integer math throughout).
DIP_BPS = 200          # dip leg: close this far below trailing 360-bar high
DIP_LOOKBACK = 360     # bars of the trailing high
BOUNCE_BPS = 10        # dip leg: trailing 10-bar return must be at least this
MOMENTUM_BPS = 40      # momentum leg: trailing 30-bar return at least this
MOMENTUM_LOOKBACK = 30

# Exits (basis points, or bars).
TRAIL_STOP_BPS = 100
STOP_LOSS_BPS = 150
TAKE_PROFIT_BPS = 400
MAX_HOLD_BARS = 720

# Pacing.
COOLDOWN_BARS = 240    # bars to wait after an exit before a main entry
TAIL_BARS = 120        # no main entries in the last this many bars

# Insurance (see module docstring).
INSURANCE_START = 1200
INSURANCE_FORCE = 1380
INSURANCE_MOMENTUM_BPS = 20
INSURANCE_NOTIONAL = 100_000_000  # $100 in quote units (USDC, 6 decimals)

MAX_SLIPPAGE_BPS = 300

# Smallest buy the harness accepts (fees.min_notional_quote_units: $1).
MIN_NOTIONAL_QUOTE_UNITS = 1_000_000


def bps_change(new, old):
    """Integer basis-points change from old to new (floored)."""
    return (new - old) * 10000 // old


class Bot:
    def __init__(self):
        self.warmup_bars = 0
        self.closes = []          # closes of CBBTC, in arrival order
        self.cash = 0             # quote units, from the account
        self.qty = 0              # base units held
        self.entry_price = 0      # fill price of the open position
        self.entry_seq = -1       # batch seq the entry fill was reported on
        self.peak_price = 0       # highest close since entry
        self.last_exit_seq = -10 ** 9
        self.buys_filled = 0
        self.buy_n = 0
        self.sell_n = 0
        # client_id -> ("buy", notional, seq) or ("sell", qty, seq)
        self.pending = {}

    def on_fill(self, fill, seq):
        """Apply one fill reported in batch seq."""
        client_id = fill.get("client_id", "")
        order = self.pending.pop(client_id, None)
        if order is None:
            return
        if fill.get("status") != "filled":
            return  # rejected: the order is gone, the bot may decide again
        kind = order[0]
        if kind == "buy":
            self.buys_filled += 1
            self.entry_price = int(fill["price"])
            # Timing comes from this batch's seq, NOT from
            # fill["decided_bar"] (a millisecond timestamp).
            self.entry_seq = seq
            self.peak_price = self.entry_price
        else:
            self.last_exit_seq = seq

    def decide(self, seq):
        """Orders for this batch (empty list when nothing to do)."""
        if seq < self.warmup_bars:
            return []
        if self.pending:
            return []  # an order is in flight; wait for its fill
        if not self.closes:
            return []

        scored_seq = seq - self.warmup_bars
        close = self.closes[-1]

        if self.qty > 0:
            if close > self.peak_price:
                self.peak_price = close
            ret_entry = bps_change(close, self.entry_price)
            ret_peak = bps_change(close, self.peak_price)
            if (
                ret_peak <= -TRAIL_STOP_BPS
                or ret_entry <= -STOP_LOSS_BPS
                or ret_entry >= TAKE_PROFIT_BPS
                or (seq - self.entry_seq) >= MAX_HOLD_BARS
            ):
                self.sell_n += 1
                client_id = "s-%d" % self.sell_n
                self.pending[client_id] = ("sell", self.qty, seq)
                return [
                    {
                        "side": "sell",
                        "client_id": client_id,
                        "symbol": SYMBOL,
                        "qty": str(self.qty),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                ]
            return []

        # Flat: look for an entry.
        if (
            scored_seq >= DIP_LOOKBACK
            and scored_seq < WINDOW_BARS - 1 - TAIL_BARS
            and (seq - self.last_exit_seq) >= COOLDOWN_BARS
        ):
            high = max(self.closes[-DIP_LOOKBACK:])
            dip = bps_change(close, high)
            bounce = bps_change(close, self.closes[-11])
            momentum = bps_change(close, self.closes[-MOMENTUM_LOOKBACK - 1])
            if (dip <= -DIP_BPS and bounce >= BOUNCE_BPS) or (
                momentum >= MOMENTUM_BPS
            ):
                order = self._buy_order(self.cash, seq)
                return [order] if order is not None else []

        # Insurance: guarantee at least one trade for the guardrails.
        if self.buys_filled == 0:
            if scored_seq >= INSURANCE_FORCE:
                order = self._buy_order(INSURANCE_NOTIONAL, seq)
                return [order] if order is not None else []
            if scored_seq >= INSURANCE_START and len(self.closes) > MOMENTUM_LOOKBACK:
                momentum = bps_change(
                    close, self.closes[-MOMENTUM_LOOKBACK - 1]
                )
                if momentum >= INSURANCE_MOMENTUM_BPS:
                    order = self._buy_order(INSURANCE_NOTIONAL, seq)
                    return [order] if order is not None else []

        return []

    def _buy_order(self, notional, seq):
        """Build a buy clamped to the cash on hand, or None to skip it.

        Never send a notional the account cannot cover: shrink the lot
        to the cash available, and send nothing at all when even the
        $1 minimum notional does not fit. A buy above the cash left is
        rejected (insufficient_cash) and a sub-$1 buy is rejected
        (below_min_notional); either way the client id is burned and
        the signal bar is missed, so the guard lives here, in the one
        place every buy is built. The client id is only spent when an
        order is actually built, never for a skipped lot.
        """
        amount = min(notional, self.cash)
        if amount < MIN_NOTIONAL_QUOTE_UNITS:
            return None
        self.buy_n += 1
        client_id = "b-%d" % self.buy_n
        self.pending[client_id] = ("buy", amount, seq)
        return {
            "side": "buy",
            "client_id": client_id,
            "symbol": SYMBOL,
            "notional_quote_units": str(amount),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def run(self):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line)
            kind = msg.get("type")
            if kind == "hello":
                self.warmup_bars = int(msg.get("warmup_bars", 0) or 0)
                continue
            if kind == "done":
                break
            if kind != "batch":
                continue
            seq = int(msg["seq"])

            for fill in msg.get("fills", []):
                self.on_fill(fill, seq)

            account = msg.get("account", {})
            self.cash = int(account.get("cash_quote_units", "0"))
            self.qty = 0
            for pos in account.get("positions", []):
                if pos.get("symbol") == SYMBOL:
                    self.qty = int(pos.get("qty", "0"))

            for bar in msg.get("bars", []):
                if bar.get("symbol") == SYMBOL:
                    self.closes.append(int(bar["c"]))

            orders = self.decide(seq)
            sys.stdout.write(
                json.dumps({"type": "reply", "seq": seq, "orders": orders})
                + "\n"
            )
            sys.stdout.flush()


if __name__ == "__main__":
    Bot().run()
