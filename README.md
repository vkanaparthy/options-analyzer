# Options Analyzer — educational, paper only

A Python program that, given a list of stocks, gives a risk-first
options analysis for each one. It does **not** place trades.

## What it does

For each ticker, for one expiry (default Dec 31, 2026):
1. Gets the live price (Yahoo chart API, no login — or Webull, with `--source webull`)
2. Gets the option chain — via yfinance live, via Webull OpenAPI (`--source webull`), or from a CSV file you give it
3. Builds 2 defined-risk case studies:
   - Bull Call Spread — buy ATM call, sell a call $5 wide above it
   - Bull Put Spread — sell ATM put, buy a put $5 wide below it
   - It tries $5, then $3, $2, $1 wide until max loss fits your cap
4. For each spread, in this order:
   - **Max loss, breakeven, probability of profit (PoP, Black-Scholes estimate), max profit**
   - Debit / credit, mid basis and ask-bid basis
   - Profit target 50% of max profit, stop at 50% of debit / 2x credit
5. Ranks by PoP / max profit, and warns: don't place both opposite
   spreads on the same ticker/expiry — together they pay out exactly
   width × $100 at expiry.

Rules baked in (Venu's mentor setup):
- $2,000 paper account (margin), max risk $500 per trade (25%) — set Sat Nov 28, 2026
- Defined-risk only, 30-45 DTE preferred
- Educational case studies only, not financial advice

## Setup

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

`requirements.txt` installs yfinance, pandas, numpy, requests, and
`webull-openapi-python-sdk` (3.1.2, only needed for `--source webull`).

On Venu's Mac, the local copy lives at
`/Users/venu4461/Desktop/code/AI/options-analyzer` — pull the latest
from GitHub there with `git pull`.

## Ticker list — in the code

Edit the list at the top of `analyze.py`:

```python
DEFAULT_TICKERS = ["AAPL", "NVDA", "QQQ", "TSLA", "SPY", "SPCX"]
```

Running with no `--tickers` analyzes that whole list. `--tickers ...`
overrides it for one run only.

## Usage

```bash
# No arguments — analyzes DEFAULT_TICKERS in the code
./venv/bin/python analyze.py

# Sample chains, offline — QQQ + NVDA Dec 31, real Optionistics quotes Fri Nov 27
./venv/bin/python analyze.py --chain sample_chains.csv --tickers QQQ NVDA \
  --price QQQ:650.99 NVDA:150.49

# Live — price + yfinance chain (Yahoo sometimes rate-limits, see below)
./venv/bin/python analyze.py --tickers AAPL NVDA QQQ TSLA SPY SPCX

# Live — Webull chains instead of Yahoo (needs .env, see below)
./venv/bin/python analyze.py --source webull --tickers QQQ

# JSON output, for piping into another program / the algo
./venv/bin/python analyze.py --chain sample_chains.csv --tickers QQQ --json

# Different expiry / risk cap / account size
./venv/bin/python analyze.py --tickers QQQ --expiry 2027-01-15 --max-risk 500 --account 2000
```

## Webull OpenAPI source — `--source webull`

This replaces Yahoo with Webull's own option chains, so the numbers
match Webull desktop. Market-data only — no trading, no orders.

1. Create an App Key + App Secret at
   https://www.webull.com/center#openApiManagement (Webull US)
2. `cp .env.example .env` and fill in the two keys in `.env`
3. Option market-data subscription is required for real-time option
   snapshots. Without it, the program fails with a clear error instead
   of inventing numbers.
4. Install: `./venv/bin/pip install -r requirements.txt`
   (adds `webull-openapi-python-sdk` 3.1.2)
5. Run:
   ```bash
   ./venv/bin/python analyze.py --source webull --tickers QQQ
   ./venv/bin/python analyze.py --source webull
   ```

How it works (`webull_source.py`):
- `instrument.list_option_contracts` — `GET /trading/instruments/options/contracts/list`,
  filtered to your expiry
- `option_market_data.get_option_snapshot` — bid/ask, IV, Greeks, in
  batches of 20 OCC symbols (e.g. `QQQ261231C00650000`), 1 request/sec
- Underlying price via `market_data.get_snapshot`
- Only strikes near ATM are fetched, so the spread math stays the same.

**Never commit `.env`.** It is in `.gitignore`. Never paste keys in chat.

Note on paper trading: Webull *does* have a separate sandbox /
paperTrade OpenAPI (separate sandbox keys, `api.sandbox.webull.com`,
simulated orders, no real money). This program does **not** use it —
`webull_source.py` is market-data only and never calls any trading
endpoint. A future paper-only trader, if one is ever built, must use
sandbox keys only, preview first, limit-only, 1 contract, and the
$500 max-loss cap.

Application name to use in Webull: `options-analyzer`
(for paper, `options-analyzer-paper`). The name is just a label —
it does not change what the code can do.

## Chain CSV format

`sample_chains.csv` — columns: `ticker,expiry,type,strike,bid,ask,iv`
`type` is `call` or `put`, `expiry` is `YYYY-MM-DD`, `iv` is optional.

Export a chain from Webull / your broker into this format, and the
program will analyze exactly those quotes — this is the reliable path
when Yahoo rate-limits yfinance.

## Tested

Fri Nov 27, 2026, in this workspace:
- Sample CSV, QQQ + NVDA Dec 31:
  - QQQ Bull Call $648/$653, debit $2.82 mid, max loss $282, max profit $218, breakeven $650.83
  - QQQ Bull Put $653/$648, credit $2.16 mid, max loss $284, max profit $216, breakeven $650.84
  - NVDA Bull Call $145/$150, debit $2.80 mid, max loss $280, max profit $220, breakeven $147.80
  - NVDA put spread not in the sample — the sample only had $140/$135 puts, no ATM put, so the program correctly skipped it.
- Live yfinance, QQQ Dec 31:
  - Bull Call $650/$655, debit $2.50, max loss $250, max profit $250, breakeven $652.50
  - Bull Put $651/$646, credit $1.95, max loss $305, max profit $195, breakeven $649.05

PoP here is ~50% because these ATM spreads have breakevens near the
current price. A deeper out-of-the-money put spread (short strike well
below price) would show ~70-75% PoP — the program will show that when
the chain has those strikes.

Sat Nov 28, 2026:
- Webull mode without keys fails cleanly with "Webull credentials
  missing" (exit 1) instead of inventing numbers; CSV mode still
  works, same QQQ / NVDA numbers as above.
- Account default changed to $2,000 / max risk $500 (was $5,000):
  JSON output now reports `"account": 2000, "max_risk": 500`.

## Limitations — read this

- Yahoo / yfinance sometimes returns 429 / timeout in this VM. If live
  mode fails, use `--chain FILE.csv` — the program says so, instead of
  inventing numbers.
- PoP is a Black-Scholes estimate from IV and DTE, not a guarantee.
- IV varies by source (QQQ IV Rank 79 on one source, 61 on another
  on Nov 27). The program uses the IV in your chain file / yfinance.
- SPCX is SpaceX, IPO Jun 12, 2026, $135, ticker SPCX on Nasdaq.
  Its options chain is new / thin — verify it exists in Webull desktop
  before analyzing it, and expect wide bid/ask.
- Paper trading only. Verify every debit/credit in Webull desktop
  before placing anything. This program places no orders at all.
- Paper account is a margin account, $2,000 (set Sat Nov 28, 2026),
  max risk $500 per trade. Margin is what allows vertical spreads
  in paper trading — do not request a live margin account.
