# Strategy

## The game

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY
against BTC on 15-minute candles (288 steps, 3 days). Every decision is
one line: hold, or buy/sell N% (20–100) of total holdings. Orders fill at
the next candle's open with a 0.3% fee. At the end, all positions are
liquidated at their latest close.

Score = final BTC × (1 − worst drawdown). That product is the whole
design brief: a strategy that gains 5% but suffers a 10% drawdown scores
0.945, worse than doing nothing. So the bot caps drawdown first and lets
a real trend pay second.

## The rules, in plain language

1. **Only trade a real trend.** Per asset, EMA(24) vs EMA(96) of closes
   (6h vs 24h). Buy 25% of total holdings when the gap between them
   freshly rises above +0.30%. A 24-hour slow EMA means the bot waits
   about a day before its first entry and only enters when the trend is
   well established. In backtests this cut whipsaw trades from hundreds
   (the 1-candle momentum baseline) to a handful.
2. **Exit three ways, whichever comes first.** Sell 100% when the EMA gap
   crosses back below zero (trend flipped), when the close falls 3% below
   the fill price (hard stop), or 4% below the peak close since entry
   (trailing stop). The stops bound the worst loss per position to about
   3% of that position — about 0.75% of total equity per asset at 25%.
3. **Don't churn.** After any sell, wait 8 steps (2h) before re-entering
   the same asset. Each round trip costs 0.6% in fees, so re-entry needs a
   fresh signal, not the same one.
4. **Don't gamble at the end.** No new buys in the last 8 steps: an order
   there barely has time to fill before the final liquidation, so it is a
   one-candle coin flip with a fee attached.
5. **Always clear the one-trade bar.** An entry with no filled trade ranks
   below every entry that traded, whatever its score. So if nothing has
   filled by step 240, the bot buys 20% of the asset with the strongest
   EMA gap. The same exit rules guard that position; in stress tests it
   cost at most ~0.6% of score.

## What it does not do

- No leverage, no shorting, no prediction of the next candle beyond the
  trend that is already visible. No fitted parameters beyond round
  numbers chosen for robustness, not for a peak on one window.
- No randomness, no clock, no network, no files: two runs on the same
  candles produce byte-identical decisions.

## Self-test (practice window, 2026-12-01 → 2026-12-04, 288 steps)

Measured with a local replay implementing the ledger rules exactly
(fills at next open, 0.3% fee, exact-integer score):

| window | score (BTC) | final (BTC) | worst drawdown | trades |
|---|---|---|---|---|
| practice (uptrend) | 1.0250 | 1.0406 | 1.50% | 5 |
| practice reversed (downtrend) | 0.9954 | 0.9979 | 0.24% | 3 |
| practice block-shuffled (choppy) | 0.9899 | 0.9950 | 0.51% | 3 |

For comparison, the kit's 1-candle momentum baseline scores 0.6209 on the
practice window (final 0.7880, drawdown 21.20%, 440 trades). The slow
trend filter is what keeps the drawdown near 1% while still catching the
uptrend.
