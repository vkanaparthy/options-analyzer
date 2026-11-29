#!/usr/bin/env python3
"""
trade_paper.py — place vertical option spreads in Webull PAPER trading,
using LIVE data (read-only) to price them.

Two separate clients, never mixed:
  * LIVE data client  — prod keys from .env, DataClient only.
    It can ONLY read market data. No trading methods exist on it.
  * PAPER trade client — sandbox keys from .env.paper, TradeClient.
    Endpoint is HARD-CODED to api.sandbox.webull.com.
    If that endpoint is not sandbox, the program refuses to run.

Paper orders are SIMULATED. No real money moves — but treat the
program as if it were live: preview first, limit-only, 1 contract,
max loss $500, DAY time-in-force.

IMPORTANT: the sandbox / paperTrade API account is a SEPARATE paper
account from the Webull app paper account where the Nov 30 A/B
spreads live. Run --accounts first and check the balance / account
id before placing anything. Do not assume it is $2,000.

Usage:
  # Both data and trading in paper (default): paper keys for data too.
  # Add --live-data only if you want live prod data to price a paper order.
  # Check both clients, list paper accounts — no order, no preview
  ./venv/bin/python trade_paper.py --accounts

  # Preview only (default, nothing is placed) — QQQ Dec 31 bull call $650/$653, debit $1.70
  ./venv/bin/python trade_paper.py --preview --ticker QQQ --expiry 2026-12-31 \
      --strategy bull-call --long-strike 650 --short-strike 653 --limit 1.70 --account-id <id>

  # Place it (paper only) — requires --place AND --confirm PAPER, plus a typed yes
  ./venv/bin/python trade_paper.py --place --confirm PAPER --ticker QQQ --expiry 2026-12-31 \
      --strategy bull-call --long-strike 650 --short-strike 653 --limit 1.70 --account-id <id>

  # Bull put spread: --strategy bull-put, --limit is the CREDIT you receive
  ./venv/bin/python trade_paper.py --preview --ticker QQQ --expiry 2026-12-31 \
      --strategy bull-put --long-strike 650 --short-strike 653 --limit 1.34 --account-id <id>

Setup:
  1. Live data keys: .env with WEBULL_APP_KEY / WEBULL_APP_SECRET (see webull_source.py)
  2. Paper keys: cp .env.paper.example .env.paper, fill in WEBULL_PAPER_APP_KEY /
     WEBULL_PAPER_APP_SECRET from the paperTrade Developer Console
     (application name: options-analyzer-paper). Never paste keys in chat.
  3. Get your paper account id: ./venv/bin/python trade_paper.py --accounts

Order format (official Webull OpenAPI, Options Trading docs):
  option_strategy VERTICAL, combo_type NORMAL, order_type LIMIT,
  legs: BUY low / SELL high for a call spread, SELL high / BUY low
  for a put spread. One order, both legs together — never legged in
  as two separate orders.
"""
import argparse
import os
import sys
import uuid

SANDBOX_ENDPOINT = "api.sandbox.webull.com"
MAX_RISK = 500.0
MAX_QTY = 1


def _load_env_file(path):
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


def _paper_env(path=".env.paper"):
    """Paper keys, from .env.paper only. Never fall back to live keys."""
    _load_env_file(path)
    _load_env_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env.paper"))
    key = os.environ.get("WEBULL_PAPER_APP_KEY")
    secret = os.environ.get("WEBULL_PAPER_APP_SECRET")
    if not key or not secret or key in ("your_paper_app_key", ""):
        raise RuntimeError(
            "Paper credentials missing. Copy .env.paper.example to .env.paper and set "
            "WEBULL_PAPER_APP_KEY / WEBULL_PAPER_APP_SECRET from the paperTrade "
            "Developer Console — never paste them in chat."
        )
    return key, secret


def get_paper_trade_client(paper_env_file=".env.paper"):
    """TradeClient hard-wired to the sandbox endpoint. Refuses anything else."""
    key, secret = _paper_env(paper_env_file)
    # Live keys must never be reused as paper keys.
    _load_env_file(".env")
    live_key = os.environ.get("WEBULL_APP_KEY")
    if live_key and key == live_key:
        raise RuntimeError(
            "Paper key is identical to the live key. Paper and live keys must be "
            "different — generate separate sandbox keys in paperTrade."
        )
    try:
        from webull.core.client import ApiClient
        from webull.trade.trade_client import TradeClient
    except ImportError as e:
        raise RuntimeError(
            "webull-openapi-python-sdk is not installed. Run: "
            "./venv/bin/pip install -r requirements.txt"
        ) from e
    api_client = ApiClient(key, secret, "us")
    # HARD GUARD: sandbox only. This is the one line that keeps this program paper-only.
    api_client.add_endpoint("us", SANDBOX_ENDPOINT)
    token_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".webull-tokens", "paper")
    os.makedirs(token_dir, exist_ok=True)
    api_client.set_token_dir(token_dir)
    return TradeClient(api_client)


def get_live_data_client():
    """DataClient from .env (live keys). Read-only by construction — no trade methods."""
    import webull_source

    return webull_source._get_client()


def _print_json(label, res):
    print(f"{label} (HTTP {res.status_code}):")
    try:
        print(res.json())
    except Exception:  # noqa: BLE001
        print(res.text[:1000])


def build_vertical_order(ticker, expiry, strategy, long_strike, short_strike, limit):
    """Return (order_dict, max_loss, max_profit, breakeven).

    Bull call: BUY low call, SELL high call, pay a debit.  side BUY.
    Bull put:  SELL high put, BUY low put, receive a credit. side SELL.
    limit is the net debit (bull call) or net credit (bull put), per contract.
    """
    if strategy not in ("bull-call", "bull-put"):
        raise ValueError("strategy must be bull-call or bull-put")
    if long_strike >= short_strike:
        raise ValueError("long strike must be below short strike (long = lower strike)")
    width = short_strike - long_strike
    if limit <= 0:
        raise ValueError("limit must be positive")
    kind = "CALL" if strategy == "bull-call" else "PUT"

    def leg(side, strike):
        return {
            "side": side,
            "quantity": "1",
            "symbol": ticker.upper(),
            "strike_price": f"{strike:.2f}",
            "option_expire_date": expiry,
            "instrument_type": "OPTION",
            "option_type": kind,
            "market": "US",
        }

    if strategy == "bull-call":
        legs = [leg("BUY", long_strike), leg("SELL", short_strike)]
        side = "BUY"
        max_loss = limit * 100
        max_profit = (width - limit) * 100
        breakeven = long_strike + limit
    else:
        legs = [leg("SELL", short_strike), leg("BUY", long_strike)]
        side = "SELL"
        max_loss = (width - limit) * 100
        max_profit = limit * 100
        breakeven = short_strike - limit
    if max_loss > MAX_RISK:
        raise ValueError(f"max loss ${max_loss:.0f} exceeds the ${MAX_RISK:.0f} cap — refuse to place")
    if max_profit <= 0:
        raise ValueError(f"limit ${limit:.2f} leaves no profit (width ${width:.2f}) — refuse to place")
    order = {
        "client_order_id": uuid.uuid4().hex[:32],
        "combo_type": "NORMAL",
        "order_type": "LIMIT",
        "quantity": "1",
        "limit_price": f"{limit:.2f}",
        "option_strategy": "VERTICAL",
        "side": side,
        "time_in_force": "DAY",
        "entrust_type": "QTY",
        "legs": legs,
    }
    return order, max_loss, max_profit, breakeven


def main():
    ap = argparse.ArgumentParser(description="Place vertical spreads in Webull PAPER only (sandbox)")
    ap.add_argument("--accounts", action="store_true", help="list paper accounts + balances, place nothing")
    ap.add_argument("--preview", action="store_true", help="preview the order only (default if neither --preview nor --place)")
    ap.add_argument("--place", action="store_true", help="place the order in paper after preview (needs --confirm PAPER + typed yes)")
    ap.add_argument("--confirm", default="", help='must be exactly "PAPER" to place')
    ap.add_argument("--ticker", help="e.g. QQQ")
    ap.add_argument("--expiry", default="2026-12-31", help="YYYY-MM-DD")
    ap.add_argument("--strategy", choices=["bull-call", "bull-put"], help="bull-call or bull-put")
    ap.add_argument("--long-strike", type=float, help="lower strike (long leg)")
    ap.add_argument("--short-strike", type=float, help="higher strike (short leg)")
    ap.add_argument("--limit", type=float, help="net debit (bull-call) or net credit (bull-put), per contract")
    ap.add_argument("--account-id", help="paper account id from --accounts")
    ap.add_argument("--env-file", default=".env", help="live data .env file (only with --live-data)")
    ap.add_argument("--paper-env-file", default=".env.paper", help="paper trading .env file")
    ap.add_argument("--live-data", action="store_true",
                    help="price the order with LIVE prod data instead of paper data (default is paper data)")
    args = ap.parse_args()

    # --- paper client (sandbox only) ---
    try:
        trade_client = get_paper_trade_client(args.paper_env_file)
    except Exception as e:  # noqa: BLE001
        print(f"Paper client unavailable: {e}", file=sys.stderr)
        raise SystemExit(1)

    if args.accounts:
        res = trade_client.account_v2.get_account_list()
        _print_json("Paper accounts", res)
        if res.status_code == 200:
            try:
                for acct in res.json().get("data", []) or []:
                    aid = acct.get("account_id") or acct.get("id")
                    if aid:
                        bal = trade_client.account_v2.get_account_balance(aid)
                        _print_json(f"Balance for {aid}", bal)
            except Exception as e:  # noqa: BLE001
                print(f"Could not fetch balances: {e}")
        print()
        print("Check: is this the paper account you expect? It is SEPARATE from the")
        print("Webull app paper account where the Nov 30 A/B spreads live. Do not")
        print("assume its balance is $2,000 until this command shows it.")
        return

    # --- order mode: need ticker / strikes / limit / account ---
    missing = [n for n, v in [
        ("--ticker", args.ticker), ("--strategy", args.strategy),
        ("--long-strike", args.long_strike), ("--short-strike", args.short_strike),
        ("--limit", args.limit), ("--account-id", args.account_id),
    ] if v is None]
    if missing:
        print(f"Missing: {', '.join(missing)} — see --help, or run --accounts first.", file=sys.stderr)
        raise SystemExit(1)

    # --- data check (read-only): paper data by default, live only with --live-data ---
    try:
        import webull_source

        if args.live_data:
            webull_source.load_env_file(args.env_file)
            data_client = get_live_data_client()
            label = "Live price (read-only, prod data)"
        else:
            data_client = webull_source.get_paper_data_client()
            label = "Paper price (read-only, sandbox data, ~15 min delayed)"
        price = webull_source.fetch_price_webull(args.ticker, data_client)
        print(f"{label}: {args.ticker} ${price:.2f}" if price else "Price unavailable — continuing with your limit, verify it in Webull desktop.")
    except Exception as e:  # noqa: BLE001
        print(f"Data check failed ({e}) — continuing with your limit, verify it in Webull desktop.")

    try:
        order, max_loss, max_profit, breakeven = build_vertical_order(
            args.ticker, args.expiry, args.strategy, args.long_strike, args.short_strike, args.limit
        )
    except ValueError as e:
        print(f"Refused: {e}", file=sys.stderr)
        raise SystemExit(1)

    print(f"\n{args.strategy} {args.ticker} {args.expiry}  ${args.long_strike:.0f}/${args.short_strike:.0f}")
    print(f"  Limit ${args.limit:.2f} ({'debit' if args.strategy == 'bull-call' else 'credit'})  |  max loss ${max_loss:.0f}  |  max profit ${max_profit:.0f}  |  breakeven ${breakeven:.2f}")
    print(f"  Order: {order['side']} 1 contract, VERTICAL, LIMIT, DAY, client_order_id {order['client_order_id']}")
    print("  Endpoint: SANDBOX ONLY (api.sandbox.webull.com) — paper, no real money.")

    # --- preview (always, before any place) ---
    res = trade_client.order_v2.preview_option(args.account_id, [order])
    _print_json("Preview", res)
    if res.status_code != 200:
        print("Preview failed — nothing placed.", file=sys.stderr)
        raise SystemExit(1)

    if not args.place:
        print("\nPreview only — nothing placed. Add --place --confirm PAPER to place it in paper.")
        return

    if args.confirm != "PAPER":
        print('\nRefused to place: pass --confirm PAPER (exactly) to place in paper.', file=sys.stderr)
        raise SystemExit(1)
    answer = input("Type PAPER to place this order in PAPER trading: ").strip()
    if answer != "PAPER":
        print("Not placed — confirmation did not match.")
        return

    res = trade_client.order_v2.place_option(args.account_id, [order])
    _print_json("Place (paper)", res)
    if res.status_code == 200:
        print(f"\nPlaced in paper. client_order_id {order['client_order_id']}")
        print("Check it in the Webull paper account, and in the app if it mirrors there.")
    else:
        print("Place failed — see above.", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
