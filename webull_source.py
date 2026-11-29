#!/usr/bin/env python3
"""
webull_source.py — Webull OpenAPI market-data source for analyze.py.

Market-data ONLY. No trading, no orders, no positions.
It reads option chains from Webull so the numbers match Webull desktop,
instead of Yahoo / yfinance.

Official SDK: webull-openapi-python-sdk
  ApiClient(app_key, app_secret, region_id)
  DataClient(api_client)
    .instrument.list_option_contracts(...)  — GET /trading/instruments/options/contracts/list
    .option_market_data.get_option_snapshot(...)  — real-time bid/ask, IV, Greeks
    .market_data.get_snapshot(...)  — underlying price

Setup (on your Mac, never in GitHub, never in chat):
  1. Create an App Key + App Secret at
     https://www.webull.com/center#openApiManagement  (Webull US)
  2. Copy .env.example to .env in this folder and fill in the two keys.
  3. Option market-data subscription is required for real-time option
     snapshots — see Webull's Subscription Guide. Without it, snapshots
     will fail with an authorization / subscription error, and the
     program will tell you so instead of inventing numbers.
  4. Run:  ./venv/bin/python analyze.py --source webull

Credentials live only in your local .env, which is gitignored.
Do NOT commit .env, do NOT paste keys into chat, do NOT put them in
analyze.py.
"""
import os
from datetime import datetime

# Webull has no paper-trading endpoint for orders. This module never
# calls any trading / order endpoint, so there is nothing to disable.
# If a future version adds trading, it must be opt-in and paper-only.


def load_env_file(path=".env"):
    """Load KEY=VALUE lines from .env into os.environ (no dotenv dependency)."""
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return True


SANDBOX_ENDPOINT = "api.sandbox.webull.com"


def _get_client(paper=False):
    """Return a DataClient, or raise a clear error if keys are missing.

    paper=False (default): live keys WEBULL_APP_KEY/SECRET from .env, prod endpoint.
    paper=True: paper keys WEBULL_PAPER_APP_KEY/SECRET from .env.paper,
    sandbox endpoint — data AND trading both in paper, one key pair.
    Sandbox data is delayed ~15 minutes by default.
    """
    if paper:
        load_env_file(".env.paper")
        load_env_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env.paper"))
        app_key = os.environ.get("WEBULL_PAPER_APP_KEY")
        app_secret = os.environ.get("WEBULL_PAPER_APP_SECRET")
        missing_msg = (
            "Paper credentials missing. Copy .env.paper.example to .env.paper and set "
            "WEBULL_PAPER_APP_KEY and WEBULL_PAPER_APP_SECRET from the paperTrade "
            "Developer Console — never paste them in chat."
        )
    else:
        load_env_file()
        # Also try .env next to this file, in case analyze.py is run from elsewhere.
        load_env_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
        app_key = os.environ.get("WEBULL_APP_KEY")
        app_secret = os.environ.get("WEBULL_APP_SECRET")
        missing_msg = (
            "Webull credentials missing. Copy .env.example to .env and set "
            "WEBULL_APP_KEY and WEBULL_APP_SECRET from "
            "https://www.webull.com/center#openApiManagement — never paste them in chat."
        )
    region = os.environ.get("WEBULL_REGION_ID", "us")
    if not app_key or not app_secret or app_key in ("your_app_key", "your_paper_app_key", ""):
        raise RuntimeError(missing_msg)
    try:
        from webull.core.client import ApiClient
        from webull.data.data_client import DataClient
    except ImportError as e:
        raise RuntimeError(
            "webull-openapi-python-sdk is not installed. Run: "
            "./venv/bin/pip install -r requirements.txt"
        ) from e
    api_client = ApiClient(app_key, app_secret, region)
    endpoint = SANDBOX_ENDPOINT if paper else os.environ.get("WEBULL_API_ENDPOINT")
    if endpoint:
        api_client.add_endpoint(region, endpoint)
    return DataClient(api_client)


def get_paper_data_client():
    """DataClient using paper keys + sandbox endpoint — both data and trading in paper."""
    return _get_client(paper=True)


def occ_symbol(ticker: str, expiry: str, kind: str, strike: float) -> str:
    """OCC symbol: ROOT + YYMMDD + C/P + strike x 1000, 8 digits.
    e.g. QQQ261231C00650000, NVDA261231P00140000"""
    yymmdd = datetime.strptime(expiry, "%Y-%m-%d").strftime("%y%m%d")
    side = "C" if kind.lower() == "call" else "P"
    return f"{ticker.upper()}{yymmdd}{side}{int(round(strike * 1000)):08d}"


def _first(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return default


def _as_list(payload):
    """Webull responses are usually {"data": [...]} or a bare list."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in ("data", "list", "contracts", "items"):
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


def fetch_price_webull(ticker: str, client=None):
    """Underlying price via Webull stock snapshot. Returns float or None."""
    from webull.data.common.category import Category

    client = client or _get_client()
    # ETFs are US_ETF in some SDK versions; try US_STOCK first, then US_ETF.
    for category in (Category.US_STOCK.name, "US_ETF"):
        try:
            res = client.market_data.get_snapshot(ticker, category)
        except Exception:
            continue
        if res.status_code != 200:
            continue
        rows = _as_list(res.json())
        if not rows:
            continue
        row = rows[0] if isinstance(rows[0], dict) else {}
        price = _first(row, "close", "last_price", "price", "lastPrice")
        if price:
            return float(price)
    return None


def build_chain_webull(ticker: str, expiry: str, price: float = None, client=None):
    """Return {"calls": {strike: {"bid":..,"ask":..,"iv":..}},
               "puts":  {strike: {"bid":..,"ask":..,"iv":..}}}
    for the given expiry, strikes near ATM only (keeps snapshot calls <= 20)."""
    from webull.data.common.category import Category

    client = client or _get_client()
    if price is None:
        price = fetch_price_webull(ticker, client)
    if not price:
        raise RuntimeError(f"Webull: could not get price for {ticker}")

    # 1. List contracts for this expiry.
    res = client.instrument.list_option_contracts(
        category=Category.US_OPTION.name,
        underlying_symbols=ticker.upper(),
        start_date=expiry,
        end_date=expiry,
    )
    if res.status_code != 200:
        raise RuntimeError(
            f"Webull: list_option_contracts failed for {ticker} {expiry}: "
            f"HTTP {res.status_code} — {res.text[:300]}"
        )
    contracts = _as_list(res.json())
    if not contracts:
        raise RuntimeError(f"Webull: no option contracts for {ticker} {expiry}")

    # 2. Keep strikes near ATM — $5-wide spreads only need a few strikes each side.
    #    Range: at least $20, or 10% of price, whichever is larger.
    band = max(20.0, price * 0.10)
    wanted = []
    for c in contracts:
        if not isinstance(c, dict):
            continue
        strike = _first(c, "strike_price", "strikePrice", "strike")
        kind = _first(c, "option_type", "optionType", "type")
        symbol = _first(c, "symbol", "option_symbol", "optionSymbol")
        if strike is None or kind is None:
            continue
        strike = float(strike)
        if abs(strike - price) > band:
            continue
        kind = str(kind).lower()
        kind = "call" if "call" in kind else "put" if "put" in kind else kind
        if not symbol:
            symbol = occ_symbol(ticker, expiry, kind, strike)
        wanted.append({"strike": strike, "kind": kind, "symbol": symbol})

    if not wanted:
        raise RuntimeError(f"Webull: no ATM contracts near ${price:.2f} for {ticker} {expiry}")

    # 3. Snapshots in batches of 20 (Webull limit per call), 1 req/sec for options.
    import time

    quotes = {}
    for i in range(0, len(wanted), 20):
        batch = wanted[i : i + 20]
        symbols = ",".join(w["symbol"] for w in batch)
        res = client.option_market_data.get_option_snapshot(symbols, Category.US_OPTION.name)
        if res.status_code != 200:
            raise RuntimeError(
                "Webull: get_option_snapshot failed "
                f"(HTTP {res.status_code}) — {res.text[:300]}. "
                "Real-time option snapshots require an option market-data subscription."
            )
        for row in _as_list(res.json()):
            if not isinstance(row, dict):
                continue
            symbol = _first(row, "symbol", "option_symbol", "optionSymbol")
            bid = _first(row, "bid_price", "bidPrice", "bid", "bid_price_1")
            ask = _first(row, "ask_price", "askPrice", "ask", "ask_price_1")
            iv = _first(row, "implied_volatility", "impliedVolatility", "iv", "volatility")
            if symbol and bid is not None and ask is not None:
                quotes[symbol] = {
                    "bid": float(bid),
                    "ask": float(ask),
                    "iv": float(iv) if iv is not None else 0.30,
                }
        time.sleep(1.1)  # option snapshot rate limit: 60/min

    calls, puts = {}, {}
    for w in wanted:
        q = quotes.get(w["symbol"])
        if not q:
            continue
        (calls if w["kind"] == "call" else puts)[w["strike"]] = q
    if not calls and not puts:
        raise RuntimeError(
            f"Webull: snapshots returned no bid/ask for {ticker} {expiry} — "
            "check your option market-data subscription."
        )
    return {"calls": calls, "puts": puts}
