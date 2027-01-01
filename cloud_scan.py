#!/usr/bin/env python3
"""Cloud-friendly 9:30C scanner for GitHub Actions (Mac-off).

Reads F&O symbols from data/reference/fo_mktlots.csv, downloads recent 15-min
candles via yfinance, computes BUY/SELL signals using the same logic as
dib_engine.scan_buy_sell, merges into existing static/scan_data.js.
"""
from __future__ import annotations

import csv
import json
import os
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parent
REF = ROOT / "data" / "reference" / "fo_mktlots.csv"
OUT = ROOT / "static" / "scan_data.js"
IST = ZoneInfo("Asia/Kolkata")


def load_master() -> dict[str, str]:
    master: dict[str, str] = {}
    with REF.open(newline="") as f:
        rows = list(csv.reader(f))
    # fo_mktlots.csv has metadata rows then header; detect symbol column
    # Expected rows like: "UNDERLYING","SYMBOL",...
    start = 0
    for i, row in enumerate(rows):
        if len(row) >= 2 and row[1].strip().upper() == "SYMBOL":
            start = i + 1
            break
    if start == 0:
        start = 4
    for row in rows[start:]:
        if len(row) < 2:
            continue
        name = row[0].strip().strip('"') or row[1].strip().strip('"')
        sym = row[1].strip().strip('"')
        if not sym or sym.upper() == "SYMBOL":
            continue
        if sym.upper() in {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"}:
            continue
        master[sym] = name
    return master


def dec(v) -> Decimal:
    # normalize yfinance float artifacts to exchange-like prices (2 decimals, then trim)
    if isinstance(v, float):
        v = round(v + 1e-9, 2)
        s = format(v, ".2f").rstrip("0").rstrip(".")
        if s == "-0":
            s = "0"
        return Decimal(s)
    return Decimal(str(v))


def to_ist(ts) -> "pd.Timestamp":
    dt = ts
    if getattr(dt, "tzinfo", None) is None:
        dt = dt.tz_localize("UTC")
    return dt.tz_convert(IST)


def fetch_bars_yfinance(symbols: list[str]) -> dict[str, dict[str, list[dict]]]:
    tickers = [f"{s}.NS" for s in symbols]
    data = yf.download(
        tickers=tickers,
        period="10d",
        interval="15m",
        group_by="ticker",
        auto_adjust=False,
        actions=False,
        progress=False,
        threads=True,
    )
    out: dict[str, dict[str, list[dict]]] = {}
    if data is None or len(data) == 0:
        return out

    def add_df(sym: str, df: pd.DataFrame):
        if df is None or df.empty:
            return
        needed = ["Open", "High", "Low", "Close"]
        if not all(c in df.columns for c in needed):
            return
        df = df.dropna(subset=needed)
        bars_by_date: dict[str, list[dict]] = defaultdict(list)
        for idx, row in df.iterrows():
            dt = to_ist(idx)
            date = dt.strftime("%Y-%m-%d")
            hm = dt.strftime("%H:%M")
            bars_by_date[date].append({
                "datetime": dt.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
                "hm": hm,
                "open": row["Open"],
                "high": row["High"],
                "low": row["Low"],
                "close": row["Close"],
            })
        if bars_by_date:
            out[sym] = dict(bars_by_date)

    if isinstance(data.columns, pd.MultiIndex):
        top = data.columns.get_level_values(0)
        for sym in symbols:
            t = f"{sym}.NS"
            if t in top:
                add_df(sym, data[t].copy())
    else:
        if len(symbols) == 1:
            add_df(symbols[0], data.copy())
    return out


def _load_upstox_instrument_map() -> dict[str, str]:
    import gzip, urllib.request
    url = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = gzip.decompress(urllib.request.urlopen(req, timeout=60).read())
    rows = json.loads(data)
    m = {}
    for r in rows:
        if r.get("segment") == "NSE_EQ" and r.get("instrument_type") == "EQ":
            ts = r.get("trading_symbol")
            ik = r.get("instrument_key")
            if ts and ik:
                m[ts] = ik
    return m


def fetch_bars_upstox(symbols: list[str], access_token: str) -> dict[str, dict[str, list[dict]]]:
    import urllib.request, urllib.parse, time as _time
    from datetime import datetime, timedelta
    inst_map = _load_upstox_instrument_map()
    to_date = datetime.now(IST).strftime("%Y-%m-%d")
    from_date = (datetime.now(IST) - timedelta(days=10)).strftime("%Y-%m-%d")
    out: dict[str, dict[str, list[dict]]] = {}
    for i, sym in enumerate(symbols):
        ik = inst_map.get(sym)
        if not ik:
            continue
        url = f"https://api.upstox.com/v2/historical-candle/{urllib.parse.quote(ik, safe='')}/15minute/{to_date}/{from_date}"
        req = urllib.request.Request(url, headers={"Accept": "application/json", "Authorization": f"Bearer {access_token}", "User-Agent": "Mozilla/5.0"})
        try:
            resp = json.loads(urllib.request.urlopen(req, timeout=20).read())
            candles = (resp.get("data") or {}).get("candles") or []
        except Exception:
            continue
        bars_by_date: dict[str, list[dict]] = defaultdict(list)
        for c in candles:
            # [timestamp, open, high, low, close, volume, oi]
            if not c or len(c) < 5:
                continue
            ts = c[0]
            try:
                dt = datetime.fromisoformat(ts)
            except Exception:
                continue
            dt = dt.astimezone(IST)
            date = dt.strftime("%Y-%m-%d")
            hm = dt.strftime("%H:%M")
            bars_by_date[date].append({
                "datetime": dt.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
                "hm": hm,
                "open": c[1],
                "high": c[2],
                "low": c[3],
                "close": c[4],
            })
        if bars_by_date:
            out[sym] = dict(bars_by_date)
        if i % 25 == 0:
            _time.sleep(0.2)
    return out


def fetch_bars(symbols: list[str]) -> dict[str, dict[str, list[dict]]]:
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
    if token:
        print("Using Upstox data source")
        try:
            out = fetch_bars_upstox(symbols, token)
            if out:
                return out
            print("Upstox returned no data, falling back to yfinance")
        except Exception as e:
            print("Upstox fetch failed, falling back to yfinance:", e)
    print("Using Yahoo Finance data source")
    return fetch_bars_yfinance(symbols)


def compute_signals(master: dict[str, str], sym_bars: dict[str, dict[str, list[dict]]]):
    buy_by_date: dict[str, list[dict]] = defaultdict(list)
    sell_by_date: dict[str, list[dict]] = defaultdict(list)

    for sym, bars in sym_bars.items():
        good_days = sorted(bars.keys())
        if len(good_days) < 2:
            continue
        for i in range(1, len(good_days)):
            d = good_days[i]
            pd_ = good_days[i - 1]
            c_bars = [r for r in bars[d] if r["hm"] == "09:15"]
            p_bars = [r for r in bars[pd_] if r["hm"] == "15:15"]
            p2_bars = [r for r in bars[pd_] if r["hm"] == "15:00"]
            if not c_bars or not p_bars or not p2_bars:
                continue
            c, p, p2 = c_bars[0], p_bars[0], p2_bars[0]
            try:
                co, ch, cl, cc = dec(c["open"]), dec(c["high"]), dec(c["low"]), dec(c["close"])
                po, ph, pl, pc = dec(p["open"]), dec(p["high"]), dec(p["low"]), dec(p["close"])
                p2o, p2h, p2l, p2c = dec(p2["open"]), dec(p2["high"]), dec(p2["low"]), dec(p2["close"])
            except (InvalidOperation, Exception):
                continue

            # BUY: 1st (09:15) 15-min candle is GREEN and Open == Low (exact)
            buy = (co == cl) and (cc > co)
            if buy:
                buy_by_date[d].append({
                    "symbol": sym,
                    "company_name": master.get(sym, sym),
                    "trade_date": d,
                    "candle_ts": c["datetime"],
                    "open": float(co), "high": float(ch), "low": float(cl), "close": float(cc),
                    "prev_open": float(po), "prev_high": float(ph), "prev_low": float(pl), "prev_close": float(pc),
                    "prev_red": pc < po,
                    "open_equals_low": co == cl,
                    "p2_open": float(p2o), "p2_high": float(p2h), "p2_low": float(p2l), "p2_close": float(p2c),
                    "p2_red": p2c < p2o,
                })

            # SELL: 1st (09:15) 15-min candle is RED and Open == High (exact)
            sell = (co == ch) and (cc < co)
            if sell:
                sell_by_date[d].append({
                    "symbol": sym,
                    "company_name": master.get(sym, sym),
                    "trade_date": d,
                    "candle_ts": c["datetime"],
                    "open": float(co), "high": float(ch), "low": float(cl), "close": float(cc),
                    "prev_open": float(po), "prev_high": float(ph), "prev_low": float(pl), "prev_close": float(pc),
                    "prev_green": pc > po,
                    "open_equals_high": co == ch,
                    "p2_open": float(p2o), "p2_high": float(p2h), "p2_low": float(p2l), "p2_close": float(p2c),
                    "p2_green": p2c > p2o,
                })

    for d in buy_by_date:
        buy_by_date[d].sort(key=lambda x: x["symbol"])
    for d in sell_by_date:
        sell_by_date[d].sort(key=lambda x: x["symbol"])
    return dict(buy_by_date), dict(sell_by_date)


def load_existing() -> dict:
    if not OUT.exists():
        return {"buy": {}, "sell": {}}
    text = OUT.read_text().strip()
    prefix = "window.__SCAN_DATA__ = "
    if text.startswith(prefix):
        text = text[len(prefix):].strip()
    if text.endswith(";"):
        text = text[:-1].strip()
    return json.loads(text)


def main():
    master = load_master()
    symbols = sorted(master.keys())
    print(f"symbols={len(symbols)}")
    if not symbols:
        raise SystemExit("No symbols found")

    print("Downloading recent 15-min data from yfinance...")
    sym_bars = fetch_bars(symbols)
    print(f"downloaded_symbols={len(sym_bars)}")

    buy, sell = compute_signals(master, sym_bars)
    print(f"new_buy_dates={len(buy)} new_sell_dates={len(sell)}")

    existing = load_existing()
    ex_buy = existing.get("buy") or {}
    ex_sell = existing.get("sell") or {}

    # merge: upsert dates we computed (recent window); keep all historical
    ex_buy.update(buy)
    ex_sell.update(sell)

    merged = {"buy": ex_buy, "sell": ex_sell}
    OUT.write_text("window.__SCAN_DATA__ = " + json.dumps(merged, separators=(",", ":")) + ";")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    # show latest date touched
    all_dates = sorted(set(ex_buy.keys()) | set(ex_sell.keys()))
    if all_dates:
        print(f"latest_date={all_dates[-1]}")


if __name__ == "__main__":
    main()
