# BTC Ledger bot: slow EMA trend-following with hard risk caps.
#
# Protocol: agent-fun/btc-ledger/v1. One JSON candle per line on stdin
# ({"asset","t","open","high","low","close","volume"}; prices are integer
# strings in pBTC per whole unit), answered with exactly one decision per
# line on stdout: {"action":"hold"} | {"action":"buy","pct":N} |
# {"action":"sell","pct":N}, N a whole number 20..100. A decision fills at
# the open of the asset's next candle, with a 0.3% fee. Nothing else is
# written anywhere: no stderr, no files.
#
# Strategy (full reasoning in STRATEGY.md):
#   * Per asset, EMA(24) vs EMA(96) of closes (6h vs 24h on 15-min candles).
#   * Buy 25% of total holdings when the EMA gap freshly rises above +0.30%.
#   * Sell 100% when the gap crosses back below zero, or the close falls 3%
#     below the fill price, or 4% below the peak close since entry.
#   * After any sell, wait 8 steps (2h) before re-entering that asset.
#   * No new buys in the last 8 steps: an order there barely has time to
#     fill before the final liquidation.
#   * Fallback: if nothing has filled by step 240, buy 20% of the asset with
#     the strongest EMA gap, so the entry always clears the "at least one
#     filled trade" bar. The same exit rules guard that position.
# Score = final BTC x (1 - worst drawdown), so the design caps drawdown
# first and lets a real trend pay second.
#
# Deterministic: no randomness, no clock, no network, integer prices for
# every comparison that matters; EMAs are plain floats, computed the same
# way on every run.

import json
import sys

STEP_MS = 15 * 60_000

# Trend lengths, in 15-minute candles.
FAST_N = 24
SLOW_N = 96
# Entry needs the EMA gap above +0.30% (in basis points of the slow EMA).
GAP_BP = 30
# Exits: 3% below the fill price, or 4% below the peak close since entry.
STOP_BP = 300
TRAIL_BP = 400
# Steps to wait after a sell before re-entering the same asset.
COOLDOWN_STEPS = 8
# Position sizes, percent of total holdings.
BUY_PCT = 25
FALLBACK_PCT = 20
# If nothing has filled by this step, take one forced small entry.
# Insurance only: a window with no normal entry would otherwise rank
# below every entry that traded, whatever its score.
FALLBACK_STEP = 240
# No new buys from this step on: too close to the final liquidation.
NOBUY_AFTER = 280

HOLD = {"action": "hold"}


class Asset:
    """One asset's trend state and open position, if any."""

    __slots__ = ("ema_f", "ema_s", "prev_gap", "gap", "n", "held",
                 "pending", "entry", "peak", "cool_until")

    def __init__(self):
        self.ema_f = None
        self.ema_s = None
        self.prev_gap = None
        self.gap = None
        self.n = 0
        self.held = False
        self.pending = None   # ("buy"/"sell", t of the deciding line)
        self.entry = None     # fill price: open of the fill candle
        self.peak = None      # highest close since entry
        self.cool_until = -1

    def settle_pending(self, t, step, fills):
        """A pending order filled at this candle's open iff this is the
        very next step; otherwise the replay rejected it and nothing changed."""
        if self.pending is None or t != self.pending[1] + STEP_MS:
            self.pending = None
            return
        if self.pending[0] == "buy":
            self.held = True
            self.entry = None  # set below from this candle's open
            self.peak = None
            fills[0] += 1
        else:
            self.held = False
            self.entry = None
            self.peak = None
            self.cool_until = step + COOLDOWN_STEPS
        self.pending = None

    def update(self, open_, close):
        """Fold this candle's close into the EMAs; record the fill price and
        the running peak when holding."""
        self.n += 1
        alpha_f = 2.0 / (FAST_N + 1)
        alpha_s = 2.0 / (SLOW_N + 1)
        f = float(close)
        self.ema_f = f if self.ema_f is None else self.ema_f + alpha_f * (f - self.ema_f)
        self.ema_s = f if self.ema_s is None else self.ema_s + alpha_s * (f - self.ema_s)
        if self.held:
            if self.entry is None:
                self.entry = open_
                self.peak = close
            elif close > self.peak:
                self.peak = close
        self.prev_gap = self.gap
        self.gap = (self.ema_f - self.ema_s) / self.ema_s if self.ema_s else 0.0

    def exit_signal(self, close):
        """True when a held position must be closed now."""
        if self.prev_gap is not None and self.prev_gap >= 0.0 > self.gap:
            return True  # trend flipped down
        if self.entry is not None and close * 10000 < self.entry * (10000 - STOP_BP):
            return True  # stop-loss
        if self.peak is not None and close * 10000 < self.peak * (10000 - TRAIL_BP):
            return True  # trailing stop
        return False

    def entry_signal(self, step):
        """True when a fresh break above the entry threshold warrants a buy."""
        thr = GAP_BP / 10000.0
        return (self.n >= SLOW_N and step < NOBUY_AFTER
                and step > self.cool_until and self.prev_gap is not None
                and self.prev_gap <= thr < self.gap)


def parse_candle(line):
    """Return (asset, t, open, close) as (str, int, int, int), or None for a
    line that is not a well-formed candle. Prices are exact integers."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, t = c.get("asset"), c.get("t")
    open_, close = c.get("open"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return None
    if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
            and isinstance(close, str) and close.isascii() and close.isdigit()):
        return None
    if len(open_) > 20 or len(close) > 20:
        return None
    return asset, t, int(open_), int(close)


def decide(line, step, views, fills):
    parsed = parse_candle(line)
    if parsed is None:
        return HOLD
    asset, t, open_, close = parsed
    v = views.setdefault(asset, Asset())
    v.settle_pending(t, step, fills)
    v.update(open_, close)
    if v.held:
        if v.exit_signal(close):
            v.pending = ("sell", t)
            return {"action": "sell", "pct": 100}
        return HOLD
    if v.entry_signal(step):
        v.pending = ("buy", t)
        return {"action": "buy", "pct": BUY_PCT}
    # Fallback: nothing filled yet and the window is nearly over. Take one
    # small position in this asset if it has the strongest trend of the
    # assets seen, so the entry clears the one-trade bar. The same exits
    # guard it.
    if (fills[0] == 0 and FALLBACK_STEP <= step < NOBUY_AFTER
            and v.n >= SLOW_N and v.gap is not None and all(
                w.gap is None or v.gap >= w.gap for w in views.values())):
        v.pending = ("buy", t)
        return {"action": "buy", "pct": FALLBACK_PCT}
    return HOLD


def main():
    """Answer every line on stdin with one decision on stdout, flushed at
    once, until end of input. Steps are counted by distinct close times."""
    views = {}
    fills = [0]
    step = -1
    last_t = None
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        try:
            t = json.loads(line).get("t")
        except ValueError:
            t = None
        if isinstance(t, int) and t != last_t:
            step += 1
            last_t = t
        out.write(json.dumps(decide(line, step, views, fills),
                             separators=(",", ":")) + "\n")
        out.flush()


main()
