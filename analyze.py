#!/usr/bin/env python3
"""
options-analyzer — educational options case-study screener, paper only.

Given a list of tickers, it gives a risk-first analysis for each one:
  max loss first, then breakeven, probability of profit, max profit,
  Greeks (approx, Black-Scholes), and a management plan.

It does NOT place trades, it does NOT give financial advice, and it
does NOT open live orders. Everything is a paper-trading case study.

How it gets data — in order of reliability:
  1. CSV chain file (--chain FILE.csv) — the reliable path.
     Export the option chain from Webull / your broker, or paste the
     quotes you already have. Columns:
       ticker,expiry,type,strike,bid,ask,iv
     type is call or put, expiry is YYYY-MM-DD, iv is optional (0.30 if blank).
     See sample_chains.csv for QQQ + NVDA Dec 31, 2026, with real
     Optionistics quotes from Fri Nov 27, 2026.
  2. Live price via Yahoo chart API (no login, usually works).
  3. Live option chain via yfinance (works on a Mac / normal network;
     Yahoo rate-limits the VM sometimes, so if it fails the program
     tells you to use --chain instead).

Usage:
  # no arguments — analyzes DEFAULT_TICKERS in the code:
  #   ["AAPL", "AMZN", "NVDA", "QQQ", "TSLA", "SPY", "SPCX", "SNDK", "CRVW"]
  ./venv/bin/python analyze.py

  # with the sample chains (works offline, no live fetch needed):
  ./venv/bin/python analyze.py --chain sample_chains.csv --tickers QQQ NVDA

  # live price + yfinance chain (needs network, may be rate-limited):
  # --tickers overrides DEFAULT_TICKERS for this one run only
  ./venv/bin/python analyze.py --tickers AAPL NVDA QQQ TSLA SPY SPCX

  # Webull OpenAPI chain (needs .env with WEBULL_APP_KEY / WEBULL_APP_SECRET,
  # see webull_source.py — market-data only, no trading):
  ./venv/bin/python analyze.py --source webull --tickers QQQ

  # pick an expiry / risk cap:
  ./venv/bin/python analyze.py --chain sample_chains.csv --tickers QQQ \
      --expiry 2026-12-31 --max-risk 500 --account 2000

  # JSON output for the algo / for piping into another program:
  ./venv/bin/python analyze.py --chain sample_chains.csv --tickers QQQ --json

Rules, from Venu's mentor setup (Wed Nov 25, 2026):
  - Beginner, $2,000 paper account (margin, Sat Nov 28, 2026), max risk $500 per trade (25%)
  - Defined-risk only, 1-2 strategies per ticker
  - Preferred 30-45 DTE swing trades
  - Risk-first: max loss, breakeven, PoP, assignment/pin risk first
  - Educational case studies only, not financial advice
"""
import argparse
import csv
import json
import math
import sys
from dataclasses import dataclass, asdict
from datetime import date, datetime

import requests

# --- Edit this list to change the tickers analyzed ---
# Add / remove tickers here. Running the program with no --tickers
# argument analyzes this whole list.
# SPCX is SpaceX, IPO Jun 12 2026, Nasdaq. APPL in the original list
# was a typo for AAPL.
DEFAULT_TICKERS = ["AAPL", "AMZN", "NVDA", "PLTR", "QQQ", "TSLA", "SPY", "SPCX", "SNDK", "CRVW",  "NBIS", "ANT"]

UA = {"User-Agent": "Mozilla/5.0 (options-analyzer educational paper trading)"}
DISCLAIMER = (
    "Educational case studies only, paper trading only, not financial advice. "
    "Verify every debit / credit in the Webull desktop app before placing anything."
)


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_pop(price: float, strike: float, iv: float, dte: int, kind: str) -> float:
    """Rough probability of profit: P(price > breakeven) for calls, P(price < breakeven) for puts.
    Uses Black-Scholes d2 with r=0.04. This is an estimate, not a guarantee."""
    if dte <= 0 or iv <= 0 or price <= 0 or strike <= 0:
        return 0.5
    t = dte / 365.0
    d2 = (math.log(price / strike) + (0.04 - 0.5 * iv * iv) * t) / (iv * math.sqrt(t))
    return norm_cdf(d2) if kind == "call" else norm_cdf(-d2)


def bs_delta(price: float, strike: float, iv: float, dte: int, kind: str) -> float:
    if dte <= 0 or iv <= 0:
        return 0.5 if kind == "call" else -0.5
    t = dte / 365.0
    d1 = (math.log(price / strike) + (0.04 + 0.5 * iv * iv) * t) / (iv * math.sqrt(t))
    return norm_cdf(d1) if kind == "call" else norm_cdf(d1) - 1.0


@dataclass
class Leg:
    kind: str  # call / put
    strike: float
    bid: float
    ask: float
    iv: float = 0.30

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2


@dataclass
class Spread:
    name: str
    ticker: str
    expiry: str
    dte: int
    width: float
    debit: float      # >0 paid, <0 received (credit stored as negative debit)
    credit: float     # >0 received
    max_loss: float
    max_profit: float
    breakeven: float
    pop: float
    long_leg: Leg
    short_leg: Leg
    basis: str  # ask-bid / mid

    def to_dict(self):
        d = asdict(self)
        d["pop_pct"] = round(self.pop * 100, 1)
        return d


def fetch_price(ticker: str):
    """Live price via Yahoo chart API. Returns dict or None."""
    try:
        r = requests.get(
            f"https://query2.finance.yahoo.com/v8/finance/chart/{ticker}?range=5d&interval=1d",
            headers=UA, timeout=15,
        )
        r.raise_for_status()
        meta = r.json()["chart"]["result"][0]["meta"]
        return {
            "price": float(meta["regularMarketPrice"]),
            "prev_close": float(meta.get("chartPreviousClose") or meta["regularMarketPrice"]),
            "high_52w": float(meta.get("fiftyTwoWeekHigh") or 0),
            "low_52w": float(meta.get("fiftyTwoWeekLow") or 0),
        }
    except Exception as e:  # noqa: BLE001 - network is best-effort, CSV is the fallback
        print(f"  [price] {ticker}: live fetch failed ({e}), use --chain / --price", file=sys.stderr)
        return None


def load_chain_csv(path: str):
    """Return {ticker: {expiry: {'calls': {strike: Leg}, 'puts': {strike: Leg}}}}"""
    chains = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            t = row["ticker"].upper()
            exp = row["expiry"]
            leg = Leg(
                kind=row["type"].lower(),
                strike=float(row["strike"]),
                bid=float(row["bid"]),
                ask=float(row["ask"]),
                iv=float(row.get("iv") or 0.30),
            )
            chains.setdefault(t, {}).setdefault(exp, {"calls": {}, "puts": {}})[leg.kind + "s"][leg.strike] = leg
    return chains


def load_chain_yfinance(ticker: str, expiry: str):
    """Best-effort yfinance chain. Returns {'calls':..., 'puts':...} or None."""
    try:
        import yfinance as yf  # noqa: PLC0415 - optional, only for live mode
        tk = yf.Ticker(ticker)
        expiries = tk.options
        if expiry not in expiries:
            # closest expiry to the requested one
            expiry = min(expiries, key=lambda e: abs((datetime.strptime(e, "%Y-%m-%d").date() - datetime.strptime(expiry, "%Y-%m-%d").date()).days))
        chain = tk.option_chain(expiry)
        out = {"calls": {}, "puts": {}}
        for _, r in chain.calls.iterrows():
            out["calls"][float(r["strike"])] = Leg("call", float(r["strike"]), float(r["bid"]), float(r["ask"]), float(r.get("impliedVolatility") or 0.30))
        for _, r in chain.puts.iterrows():
            out["puts"][float(r["strike"])] = Leg("put", float(r["strike"]), float(r["bid"]), float(r["ask"]), float(r.get("impliedVolatility") or 0.30))
        return expiry, out
    except Exception as e:  # noqa: BLE001
        print(f"  [chain] {ticker}: yfinance failed ({e}), use --chain FILE.csv", file=sys.stderr)
        return None, None


def atm_strike(price: float, strikes, width: float) -> float:
    """ATM strike on the width grid, closest to price."""
    if not strikes:
        return round(price / width) * width
    return min(strikes, key=lambda s: abs(s - price))


def build_call_spread(ticker, price, chain, expiry, dte, width, basis="mid"):
    calls = chain["calls"]
    if not calls:
        return None
    # Long leg: highest strike at or below price, on the width grid if possible.
    candidates = [s for s in sorted(calls) if s <= price]
    if not candidates:
        return None
    for long_strike in reversed(candidates):
        short_strike = long_strike + width
        if short_strike in calls:
            break
    else:
        return None
    long_leg, short_leg = calls[long_strike], calls[short_strike]
    if basis == "mid":
        debit = long_leg.mid - short_leg.mid
    else:
        debit = long_leg.ask - short_leg.bid
    if debit <= 0:
        return None
    iv = long_leg.iv
    return Spread(
        name="Bull Call Spread", ticker=ticker, expiry=expiry, dte=dte, width=width,
        debit=round(debit, 2), credit=0.0,
        max_loss=round(debit * 100, 2), max_profit=round((width - debit) * 100, 2),
        breakeven=round(long_strike + debit, 2),
        pop=bs_pop(price, long_strike + debit, iv, dte, "call"),
        long_leg=long_leg, short_leg=short_leg, basis=basis,
    )


def build_put_spread(ticker, price, chain, expiry, dte, width, basis="mid"):
    puts = chain["puts"]
    if not puts:
        return None
    # Short leg: lowest strike at or above price; long leg is width below it.
    candidates = [s for s in sorted(puts) if s >= price]
    if not candidates:
        return None
    for short_strike in candidates:
        long_strike = short_strike - width
        if long_strike in puts:
            break
    else:
        return None
    short_leg, long_leg = puts[short_strike], puts[long_strike]
    if basis == "mid":
        credit = short_leg.mid - long_leg.mid
    else:
        credit = short_leg.bid - long_leg.ask
    if credit <= 0:
        return None
    iv = short_leg.iv
    return Spread(
        name="Bull Put Spread", ticker=ticker, expiry=expiry, dte=dte, width=width,
        debit=round(-credit, 2), credit=round(credit, 2),
        max_loss=round((width - credit) * 100, 2), max_profit=round(credit * 100, 2),
        breakeven=round(short_strike - credit, 2),
        # Bull put wins if price stays ABOVE breakeven, so PoP is P(price > breakeven).
        pop=bs_pop(price, short_strike - credit, iv, dte, "call"),
        long_leg=long_leg, short_leg=short_leg, basis=basis,
    )


def analyze_ticker(ticker, price_info, chain, expiry, max_risk, account):
    price = price_info["price"] if price_info else None
    if price is None or chain is None:
        return {"ticker": ticker, "error": "no price or no chain — use --chain FILE.csv with a live price, or check the ticker"}
    dte = (datetime.strptime(expiry, "%Y-%m-%d").date() - date.today()).days
    # Try widths widest-first for a $5-wide, then narrow until max loss fits.
    # Low-priced stocks (<$50) start at $1 wide.
    widths = [5.0, 3.0, 2.0, 1.0] if price >= 50 else [1.0, 2.0, 5.0]
    results = []
    for width in widths:
        for basis in ("mid", "ask-bid"):
            call = build_call_spread(ticker, price, chain, expiry, dte, width, basis)
            put = build_put_spread(ticker, price, chain, expiry, dte, width, basis)
            for s in (call, put):
                if s and s.max_loss <= max_risk and s.max_loss > 0:
                    results.append(s)
        if results:
            break
    # Keep one per strategy, mid basis preferred (ask-bid is the worst-case).
    best = {}
    for s in results:
        key = s.name
        if key not in best or (s.basis == "mid" and best[key].basis != "mid"):
            best[key] = s
    ivs = [l.iv for l in list(chain["calls"].values()) + list(chain["puts"].values()) if l.iv]
    return {
        "ticker": ticker,
        "price": price,
        "prev_close": price_info.get("prev_close"),
        "expiry": expiry,
        "dte": dte,
        "iv_atm_approx": round(sum(ivs) / len(ivs), 3) if ivs else None,
        "max_risk": max_risk,
        "account": account,
        "spreads": [s.to_dict() for s in best.values()],
        "note": "Mid basis is the expected fill; ask-bid is the worst case. Verify in Webull desktop before placing.",
    }


def fmt_spread(s: dict) -> str:
    lines = [
        f"  {s['name']} — {s['ticker']} {s['expiry']} ({s['dte']} DTE), ${s['width']:.0f} wide, {s['basis']} basis",
        f"    Long: {s['long_leg']['kind']} ${s['long_leg']['strike']:.0f}  bid ${s['long_leg']['bid']:.2f} / ask ${s['long_leg']['ask']:.2f}",
        f"    Short: {s['short_leg']['kind']} ${s['short_leg']['strike']:.0f}  bid ${s['short_leg']['bid']:.2f} / ask ${s['short_leg']['ask']:.2f}",
        f"    MAX LOSS ${s['max_loss']:.0f}  |  breakeven ${s['breakeven']:.2f}  |  PoP ~{s['pop_pct']:.0f}%  |  max profit ${s['max_profit']:.0f}",
        f"    Debit ${s['debit']:.2f} / credit ${s['credit']:.2f} — profit target 50% of max profit, stop if loss hits 50% of debit / 2x credit.",
    ]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Options analyzer — educational, paper only")
    ap.add_argument("--tickers", nargs="+", default=None, help="e.g. AAPL NVDA QQQ TSLA SPY SPCX — if omitted, uses DEFAULT_TICKERS in the code")
    ap.add_argument("--chain", help="CSV chain file, columns ticker,expiry,type,strike,bid,ask,iv")
    ap.add_argument("--expiry", default="2026-12-31", help="expiry YYYY-MM-DD, default 2026-12-31 (34 DTE from Nov 27)")
    ap.add_argument("--max-risk", type=float, default=500, help="max loss per trade, default $500")
    ap.add_argument("--account", type=float, default=2000, help="paper account size, default $2000")
    ap.add_argument("--price", nargs="*", help="override price: TICKER:PRICE, e.g. QQQ:650.99")
    ap.add_argument("--source", choices=["yahoo", "webull"], default="yahoo",
                    help="chain source: yahoo (yfinance, default) or webull (official Webull OpenAPI, needs .env)")
    ap.add_argument("--paper", action="store_true",
                    help="with --source webull: use paper keys (.env.paper) + sandbox endpoint for data — both data and trading in paper")
    ap.add_argument("--env-file", default=".env", help="Webull .env file, default .env (only used with --source webull)")
    ap.add_argument("--json", action="store_true", help="output JSON instead of text")
    args = ap.parse_args()

    price_overrides = {}
    for p in args.price or []:
        t, v = p.split(":")
        price_overrides[t.upper()] = float(v)

    chains = load_chain_csv(args.chain) if args.chain else {}
    out = []
    tickers = args.tickers if args.tickers else DEFAULT_TICKERS
    webull_client = None
    if args.source == "webull":
        try:
            import webull_source
            webull_source.load_env_file(args.env_file)
            webull_client = webull_source._get_client(paper=args.paper)
        except Exception as e:  # noqa: BLE001 - report clearly, don't invent numbers
            print(f"Webull source unavailable: {e}", file=sys.stderr)
            print("Fix .env, or run without --source webull to use Yahoo / CSV.", file=sys.stderr)
            raise SystemExit(1)
    for ticker in [t.upper() for t in tickers]:
        # SPCX is SpaceX, IPO Jun 12 2026 — note it in the output, don't silently skip it.
        price_info = None
        if ticker in price_overrides:
            price_info = {"price": price_overrides[ticker], "prev_close": price_overrides[ticker]}
        else:
            price_info = fetch_price(ticker)
        chain = None
        expiry = args.expiry
        if ticker in chains and expiry in chains[ticker]:
            chain = chains[ticker][expiry]
        elif ticker in chains:
            expiry = sorted(chains[ticker])[-1]
            chain = chains[ticker][expiry]
        elif args.source == "webull":
            try:
                import webull_source
                if price_info is None:
                    wb_price = webull_source.fetch_price_webull(ticker, webull_client)
                    if wb_price:
                        price_info = {"price": wb_price, "prev_close": wb_price}
                raw = webull_source.build_chain_webull(
                    ticker, expiry, price_info["price"] if price_info else None, webull_client
                )
                chain = {
                    "calls": {s: Leg("call", s, v["bid"], v["ask"], v.get("iv", 0.30)) for s, v in raw["calls"].items()},
                    "puts": {s: Leg("put", s, v["bid"], v["ask"], v.get("iv", 0.30)) for s, v in raw["puts"].items()},
                }
            except Exception as e:  # noqa: BLE001
                out.append({"ticker": ticker, "error": f"Webull failed: {e}"})
                continue
        else:
            expiry, chain = load_chain_yfinance(ticker, expiry)
        out.append(analyze_ticker(ticker, price_info, chain, expiry, args.max_risk, args.account))

    if args.json:
        print(json.dumps({"disclaimer": DISCLAIMER, "results": out}, indent=2))
        return

    print("OPTIONS ANALYZER — educational case studies, paper only")
    print(DISCLAIMER)
    print()
    for r in out:
        if "error" in r:
            print(f"{r['ticker']}: {r['error']}")
            print()
            continue
        print(f"{r['ticker']}  price ${r['price']:.2f}  expiry {r['expiry']} ({r['dte']} DTE)  IV~{r['iv_atm_approx']}  max risk ${r['max_risk']:.0f}")
        if not r["spreads"]:
            print("  No defined-risk spread fits the $500 max-loss cap at this width — try a narrower width or a later expiry.")
        for s in r["spreads"]:
            print(fmt_spread(s))
        print(f"  {r['note']}")
        print()
    print("Ranking: highest PoP first is usually the put spread; highest max profit is usually the call spread.")
    print("Do not place both opposite spreads on the same ticker/expiry — together they pay out exactly width x $100 at expiry.")


if __name__ == "__main__":
    main()
