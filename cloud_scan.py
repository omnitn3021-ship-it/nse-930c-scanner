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
from datetime import datetime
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
        period="20d",
        interval="60m",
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
        # sort bars within each day by time
        for d in bars_by_date:
            bars_by_date[d].sort(key=lambda x: x["hm"])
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
        url = f"https://api.upstox.com/v2/historical-candle/{urllib.parse.quote(ik, safe='')}/60minute/{to_date}/{from_date}"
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
        for d in bars_by_date:
            bars_by_date[d].sort(key=lambda x: x["hm"])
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

    # Determine last 10 trading sessions globally
    all_dates = set()
    for sym, bars in sym_bars.items():
        all_dates.update(bars.keys())
    sessions = sorted(all_dates)
    last10 = set(sessions[-10:]) if len(sessions) > 10 else set(sessions)

    for sym, bars in sym_bars.items():
        # build chronological list of 1h candles across days
        seq = []
        for d in sorted(bars.keys()):
            for b in bars[d]:
                bb = dict(b)
                bb["date"] = d
                seq.append(bb)
        if len(seq) < 3:
            continue

        for i in range(2, len(seq)):
            c3 = seq[i-2]  # oldest
            c2 = seq[i-1]  # middle
            c1 = seq[i]    # latest
            d = c1["date"]
            if d not in last10:
                continue
            try:
                o1,h1,l1,c_1 = dec(c1["open"]), dec(c1["high"]), dec(c1["low"]), dec(c1["close"])
                o2,h2,l2,c_2 = dec(c2["open"]), dec(c2["high"]), dec(c2["low"]), dec(c2["close"])
                o3,h3,l3,c_3 = dec(c3["open"]), dec(c3["high"]), dec(c3["low"]), dec(c3["close"])
            except Exception:
                continue

            # BUY - Bullish gap-up (all must pass)
            buy = (
                c_1 > o1 and            # 1. Candle 1 GREEN
                o1 == l1 and            # 2. Candle 1 Open == Low
                o1 > h3 and             # 3. Candle 1 Open > Candle 3 High (gap up)
                c_2 < o2 and            # 4. Candle 2 RED
                c_3 < l2                # 5. Candle 3 Close < Candle 2 Low
            )
            if buy:
                buy_by_date[d].append({
                    "symbol": sym,
                    "company_name": master.get(sym, sym),
                    "trade_date": d,
                    "candle_ts": c1["datetime"],
                    "open": float(o1), "high": float(h1), "low": float(l1), "close": float(c_1),
                    "prev_open": float(o2), "prev_high": float(h2), "prev_low": float(l2), "prev_close": float(c_2),
                    "p2_open": float(o3), "p2_high": float(h3), "p2_low": float(l3), "p2_close": float(c_3),
                    "open_equals_low": o1 == l1,
                    "candle1_green": c_1 > o1,
                    "candle2_red": c_2 < o2,
                    "gap_up_above_c3_high": o1 > h3,
                    "c3_close_below_c2_low": c_3 < l2,
                })

            # SELL - Bearish gap-down (all must pass)
            sell = (
                c_1 < o1 and            # 1. Candle 1 RED
                o1 == h1 and            # 2. Candle 1 Open == High
                o1 < l3 and             # 3. Candle 1 Open < Candle 3 Low (gap down)
                c_2 > o2 and            # 4. Candle 2 GREEN
                c_3 > h2                # 5. Candle 3 Close > Candle 2 High
            )
            if sell:
                sell_by_date[d].append({
                    "symbol": sym,
                    "company_name": master.get(sym, sym),
                    "trade_date": d,
                    "candle_ts": c1["datetime"],
                    "open": float(o1), "high": float(h1), "low": float(l1), "close": float(c_1),
                    "prev_open": float(o2), "prev_high": float(h2), "prev_low": float(l2), "prev_close": float(c_2),
                    "p2_open": float(o3), "p2_high": float(h3), "p2_low": float(l3), "p2_close": float(c_3),
                    "open_equals_high": o1 == h1,
                    "candle1_red": c_1 < o1,
                    "candle2_green": c_2 > o2,
                    "gap_down_below_c3_low": o1 < l3,
                    "c3_close_above_c2_high": c_3 > h2,
                })

    for d in buy_by_date:
        buy_by_date[d].sort(key=lambda x: (x["candle_ts"], x["symbol"]))
    for d in sell_by_date:
        sell_by_date[d].sort(key=lambda x: (x["candle_ts"], x["symbol"]))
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

    # keep only this scan window (last 10 trading sessions)
    all_dates_set = set()
    for sym, bars in sym_bars.items():
        all_dates_set.update(bars.keys())
    sessions = sorted(all_dates_set)
    last10 = sessions[-10:] if len(sessions) > 10 else sessions
    merged = {"buy": buy, "sell": sell, "sessions": last10, "generated_at": datetime.now(IST).isoformat()}
    OUT.write_text("window.__SCAN_DATA__ = " + json.dumps(merged, separators=(",", ":")) + ";")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    all_dates = sorted(set(buy.keys()) | set(sell.keys()))
    if all_dates:
        print(f"latest_date={all_dates[-1]}")
    print(f"total_buy={sum(len(v) for v in buy.values())} total_sell={sum(len(v) for v in sell.values())} sessions={last10}")


if __name__ == "__main__":
    main()
