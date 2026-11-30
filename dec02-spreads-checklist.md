# Dec 02 Spreads — Step-by-Step Process & Checklist

Start: Wed Dec 02, 2026. Expiry: Thu Dec 31, 2026 (29 DTE — fits the 30–45 DTE swing plan, close enough).
Account: $2,000 paper (margin), max risk $500 per trade. Defined-risk only, 1 contract.
Rule learned from Nov 30: ONE direction per stock per expiry — never a bull spread AND a bear spread on the same stock at the same time.

## Step 1 — Close out Nov 30 first (Mon Nov 30)
- [ ] 6:15am PT check: NVDA premarket price, A and B values
- [ ] Close A near max if NVDA > $150, close B for residual — do NOT hold both to expiry (-$13.24 locked in)
- [ ] Record the result in your journal: what you got for A, what you got for B, total P/L
- [ ] Write the lesson in one line: "One direction only — A or B, never both"

## Step 2 — Screen, Dec 02 morning
- [ ] Run: `./venv/bin/python analyze.py --source webull --paper`
  - No-args = all 6 tickers: AAPL, NVDA, QQQ, TSLA, SPY, SPCX
  - Paper data is ~15 min delayed — re-check the live price in Webull desktop before placing
- [ ] For each ticker, note: price, IV, max loss, max profit, breakeven, PoP
- [ ] Reject any spread with max loss > $500
- [ ] Reject SPCX if the Dec 08 lock-up (798M shares) worries you — note it, don't ignore it
- [ ] Shortlist 1–2 spreads only

## Step 3 — Pick ONE trade
- [ ] Pick ONE ticker, ONE direction, ONE spread
- [ ] Write it in one sentence: "Bullish on QQQ, Bull Call $650/$653, Dec 31"
- [ ] Confirm the numbers, risk-first:
  - [ ] Max loss $___
  - [ ] Max profit $___
  - [ ] Breakeven $___
  - [ ] PoP ___%
  - [ ] Debit / credit $___
  - [ ] Why this trade? (1 sentence — trend, IV, level)
- [ ] Profit target: 50% of max profit. Stop: lose 50% of debit paid (call spread) / 2x credit received (put spread)

## Step 4 — Preview, then place (paper only)
- [ ] Preview first:
  `./venv/bin/python trade_paper.py --preview --ticker ___ --expiry 2026-12-31 --strategy bull-call --long-strike ___ --short-strike ___ --limit ___ --account-id ___`
- [ ] Check the preview against Step 3: same strikes, same limit, max loss ≤ $500, VERTICAL, LIMIT, DAY, 1 contract
- [ ] Check the live debit in Webull desktop — if it's moved, update the limit, don't chase it
- [ ] Place only with `--place --confirm PAPER`, then type PAPER
- [ ] Screenshot the fill: debit, max loss, max profit, breakeven
- [ ] Record the fill in your journal

## Step 5 — Manage (Dec 02 → Dec 31)
- [ ] Check once a day, not all day — price, spread value, days left
- [ ] Close at 50% of max profit — don't wait for max
- [ ] Close at the stop — don't hold and hope
- [ ] If price moves against you, do NOT add the opposite spread to "hedge" it
- [ ] 7–14 days to expiry: Theta speeds up — decide: close, or let it run to the plan, no new entries

## Step 6 — Close & review
- [ ] Close by Dec 31, or at target/stop, whichever comes first
- [ ] Record: entry, exit, P/L, days held, what worked, what didn't
- [ ] One lesson per trade — write it down before the next trade

## Hard rules — do not break these
- Paper only. No live trades.
- Max loss $500 per trade, $2,000 account.
- Defined-risk verticals only. No naked options, no 0DTE.
- One direction per stock per expiry.
- Preview before every place. Limit orders only.
- Never leg a spread in as two separate orders without explicit say-so.
