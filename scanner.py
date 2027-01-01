#!/usr/bin/env python3
"""
100x Indian Equity Auto-Discovery Engine (v2.0 - Final Robust Version)
----------------------------------------------------------------------
Purpose: Automated Python Full-Market & Sector Momentum Scanner.
Target: NSE Sectoral Trends + 100x-potential Indian stocks.
Output: JSON Webhook to Google Sheets.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import pandas as pd
import requests

try:
    import yfinance as yf
except ImportError:
    yf = None

# --- Configuration ---
SECTOR_INDICES = {
    "IT": "^CNXIT",
    "Pharma": "^CNXPHARMA",
    "Auto": "^CNXAUTO",
    "Energy": "^CNXENERGY",
    "Metals": "^CNXMETAL",
    "Infra": "^CNXINFRA",
    "Realty": "^CNXREALTY",
    "Consum": "^CNXCONSUM",
    "PSE": "^CNXPSE",
}

NSE_LIST_URLS = [
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://archives.nseindia.com/content/indices/ind_niftymicrocap250list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_niftymicrocap250list.csv",
]

FALLBACK_UNIVERSE = [
    "RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "BHARTIARTL",
    "LT", "ITC", "KOTAKBANK", "ASIANPAINT", "MARUTI", "SUNPHARMA", "TITAN",
    "BAJFINANCE", "HINDUNILVR", "ADANIENT", "ADANIPORTS", "MOTHERSON",
    "TATAMOTORS", "TATASTEEL", "TATACONSUM", "TVSMOTOR", "DIVISLAB",
    "HCLTECH", "UPL", "BAJAJ-AUTO", "BAJAJHLD", "SHREECEM", "DABUR",
    "EICHERMOT", "BRITANNIA", "GRANILES", "ULTRACEMCO", "BOSCHLTD",
    "DMART", "CIPLA", "HERGOCAPI", "MFSL", "PIDILITIND", "SIEMENS", "TRENT",
    "HAL", "BEL", "M&M", "BHEL", "NTPC", "POWERGRID", "TATAPOWER",
    "INDUSINDBK", "FEDERALBNK", "BANDHANBNK", "IDEA", "POLYCAB", "ZOMATO"
]

CANDIDATE_LIMIT = 15

# --- Utilities ---
def _safe_ticker(s: str) -> str:
    s = str(s).strip().upper()
    if s.endswith(".NS") or s.startswith("^"):
        return s
    return f"{s}.NS"

def download_data(symbols: list[str], period="1y"):
    """Robust download of yfinance data with 1D Series conversion."""
    if not symbols or yf is None:
        return {}
    
    safe_syms = [_safe_ticker(s) for s in symbols]
    data_map = {}
    
    try:
        raw = yf.download(safe_syms, period=period, interval="1d", progress=False, auto_adjust=True)
    except Exception as e:
        print(f"      [!] Download failed: {e}")
        return {}

    if raw.empty:
        return {}

    # Handle MultiIndex vs SingleIndex
    if isinstance(raw.columns, pd.MultiIndex):
        # raw['Close'] is a DataFrame where columns are Tickers
        if 'Close' in raw.columns.levels[0]:
            close_df = raw['Close']
            for ticker in close_df.columns:
                # Clean key for map (remove .NS)
                key = str(ticker).replace(".NS", "").upper()
                series = close_df[ticker].dropna()
                if not series.empty:
                    data_map[key] = series
    else:
        # Single ticker download
        if 'Close' in raw.columns:
            key = str(safe_syms[0]).replace(".NS", "").upper()
            series = raw['Close'].dropna()
            if not series.empty:
                data_map[key] = series
                
    return data_map

def get_rs(close: pd.Series, bench: pd.Series, period=126):
    """Calculate Relative Strength vs Benchmark."""
    if close is None or bench is None or close.empty or bench.empty:
        return 0.0
    
    # Align both series
    combined = pd.concat([close, bench], axis=1, join='inner').dropna()
    if len(combined) < period + 5:
        return 0.0
    
    s = combined.iloc[:, 0]
    b = combined.iloc[:, 1]
    
    try:
        s_ret = (s.iloc[-1] / s.iloc[-period - 1]) - 1
        b_ret = (b.iloc[-1] / b.iloc[-period - 1]) - 1
        return float(s_ret - b_ret)
    except:
        return 0.0

def check_trend(close: pd.Series):
    """Above Both 50 DMA and 200 DMA filter."""
    if len(close) < 205:
        return False
    ma50 = close.rolling(50).mean().iloc[-1]
    ma200 = close.rolling(200).mean().iloc[-1]
    curr = close.iloc[-1]
    return (curr > ma50) and (curr > ma200)

def fetch_fundamentals(ticker: str):
    """Fetch 100x Growth Metrics with fallback safety."""
    res = {"rev": 0.0, "roe": 0.0, "de": 0.0, "peg": 0.0, "price": 0.0, "sector": "Other"}
    if yf is None: return res
    try:
        t = yf.Ticker(_safe_ticker(ticker))
        info = t.info
        res["rev"] = info.get("revenueGrowth", 0.0)
        res["roe"] = info.get("returnOnEquity", 0.0)
        res["de"] = info.get("debtToEquity", 0.0)
        if res["de"] > 10: res["de"] /= 100.0 # Normalize 44.0 -> 0.44
        res["peg"] = info.get("pegRatio", 0.0)
        res["price"] = info.get("currentPrice", info.get("previousClose", 0.0))
        res["sector"] = info.get("sector", "Other")
    except:
        pass
    return res

def load_universe():
    """Combine NSE 500 + Microcap 250 to reach 750-800 stocks."""
    print("[1/3] Fetching NSE Universe...")
    all_symbols = []
    for url in NSE_LIST_URLS:
        try:
            r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200:
                df = pd.read_csv(pd.io.common.StringIO(r.text))
                sym_col = next((c for c in df.columns if "symbol" in c.lower()), df.columns[0])
                symbols = df[sym_col].dropna().astype(str).str.strip().str.upper().tolist()
                all_symbols.extend(symbols)
                print(f"      Loaded {len(symbols)} symbols from {url.split('/')[-1]}")
        except Exception as e:
            print(f"      [!] Failed: {url.split('/')[-1]} ({e})")
    # Deduplicate while preserving order
    unique_symbols = list(dict.fromkeys(all_symbols))
    if len(unique_symbols) >= 100:
        print(f"      NSE combined universe: {len(unique_symbols)} stocks")
        return unique_symbols
    print("      Using fallback universe (NSE Unreachable)")
    return FALLBACK_UNIVERSE

# --- Main Logic ---
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Print payload instead of sending")
    args = parser.parse_args()

    print("\n" + "="*60)
    print(" 100X INDIAN EQUITY AUTO-DISCOVERY ENGINE ")
    print("="*60 + "\n")

    # 1. Benchmark & Sector Radar
    print("[2/3] Analyzing Sector Momentum...")
    sector_syms = list(SECTOR_INDICES.values()) + ["^NSEI"]
    sector_map = download_data(sector_syms)
    bench = sector_map.get("^NSEI")
    
    sector_ranks = []
    for name, sym in SECTOR_INDICES.items():
        s_key = sym.replace("^", "")
        s_close = sector_map.get(s_key)
        if s_close is not None:
            rs3 = get_rs(s_close, bench, 63)
            rs6 = get_rs(s_close, bench, 126)
            sector_ranks.append({
                "sector": name,
                "rs_3m": round(rs3 * 100, 2),
                "rs_6m": round(rs6 * 100, 2)
            })
    
    sector_ranks.sort(key=lambda x: x["rs_6m"], reverse=True)
    top_3_sectors = sector_ranks[:3]
    for i, s in enumerate(top_3_sectors, 1):
        print(f"      {i}. {s['sector']:<10} | 6M RS: {s['rs_6m']:>7}%")

    # 2. Candidate Discovery
    print("\n[3/3] Scanning Full-Market for 100x Potential...")
    full_universe = load_universe()
    candidates = []
    
    # Batch processing to prevent timeout/throttle (limited to top 250 for speed in GitHub Actions)
    scan_limit = 850
    batch_size = 50
    
    processed_count = 0
    for i in range(0, min(len(full_universe), scan_limit), batch_size):
        batch = full_universe[i : i+batch_size]
        batch_map = download_data(batch)
        
        for ticker in batch:
            close = batch_map.get(ticker)
            if close is not None and check_trend(close):
                rs6 = get_rs(close, bench, 126)
                if rs6 > 0.10: # Momentum Gate
                    f = fetch_fundamentals(ticker)
                    # 100x Quality Filters: Growth > 10%, ROE > 12%, Debt < 1.5
                    if f["rev"] > 0.10 and f["roe"] > 0.12 and f["de"] < 1.5:
                        candidates.append({
                            "ticker": ticker,
                            "sector": f["sector"],
                            "rs_6m": round(rs6 * 100, 2),
                            "revenue_growth": round(f["rev"] * 100, 1),
                            "roe": round(f["roe"] * 100, 1),
                            "de": round(f["de"], 2),
                            "peg": round(f["peg"], 2),
                            "price": round(f["price"], 2),
                            "rank": 0 # Placeholder for sorting
                        })
        processed_count += len(batch)
        print(f"      Processed {processed_count} stocks...")

    # Rank and finalize
    candidates.sort(key=lambda x: x["rs_6m"], reverse=True)
    final_picks = candidates[:CANDIDATE_LIMIT]
    for i, p in enumerate(final_picks, 1):
        p["rank"] = i
        print(f"      #{i} {p['ticker']:<12} | RS: {p['rs_6m']:>6}% | Price: ₹{p['price']}")

    # 3. Payload Delivery
    payload = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "sectors": top_3_sectors,
        "candidates": final_picks
    }

    if args.dry_run:
        print("\n[DRY RUN] Payload Summary:")
        print(json.dumps(payload, indent=2))
        return

    webhook_url = os.environ.get("SHEET_WEBHOOK_URL")
    if not webhook_url:
        print("\n[!] SHEET_WEBHOOK_URL missing. Skipping send.")
        return

    try:
        r = requests.post(webhook_url, json=payload, timeout=30)
        print(f"\n[+] Webhook Sent. Response: {r.status_code}")
    except Exception as e:
        print(f"\n[!] Webhook Error: {e}")

if __name__ == "__main__":
    main()
