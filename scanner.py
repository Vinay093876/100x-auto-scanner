#!/usr/bin/env python3
"""
100x Indian Equity Auto-Discovery Engine (v3.0 - Robust with Fallbacks)
----------------------------------------------------------------------
Purpose: Automated Python Full-Market & Sector Momentum Scanner.
Target: NSE Sectoral Trends + 100x-potential Indian stocks.
Output: JSON Webhook to Google Sheets.
Features: Multi-source data fetch with Yahoo Finance fallback.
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

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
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

# Primary NSE data sources (with mirrors)
NSE_LIST_URLS = [
    # Official NSE archives (primary)
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
    # Mirror sources
    "https://www.nseindia.com/api/quote-equity?symbol=RELIANCE",
    # Yahoo Finance backup list (tickers)
    "YAHOO_NSE_MAJOR",
]

# Built-in fallback universe (large-cap + mid-cap NSE majors, deduplicated)
FALLBACK_UNIVERSE = [
    "RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "BHARTIARTL",
    "LT", "ITC", "KOTAKBANK", "ASIANPAINT", "MARUTI", "SUNPHARMA", "TITAN",
    "BAJFINANCE", "HINDUNILVR", "ADANIENT", "ADANIPORTS", "MOTHERSON",
    "TATAMOTORS", "TATASTEEL", "TATACONSUM", "TVSMOTOR", "DIVISLAB",
    "HCLTECH", "UPL", "BAJAJ-AUTO", "BAJAJHLDNG", "SHREECEM", "DABUR",
    "EICHERMOT", "BRITANNIA", "GRANULES", "ULTRACEMCO", "BOSCHLTD",
    "DMART", "CIPLA", "HEROMOTOCO", "MFSL", "PIDILITIND", "SIEMENS",
    "LTIM", "CUMMINSIND", "TRENT", "NYKAA", "HAL", "BEL", "ABB", "M&M",
    "BHEL", "NTPC", "POWERGRID", "TATAPOWER", "INDUSINDBK", "FEDERALBNK",
    "BANDHANBNK", "IDEA", "POLICYBZR", "COFORGE", "CGPOWER", "ICICIPRULI",
    "JSWSTEEL", "BHARATFORGE", "EXIDEIND", "NAVINFLUOR", "PEL", "SUNTV",
    "ASTRAL", "ATUL", "BALKRISIND", "BANKBARODA", "BANKINDIA", "BPCL",
    "CANFINHOME", "CHOLAFIN", "CRISIL", "DALBHARAT", "GODREJCP", "HAVELLS",
    "ICICIGI", "IDFCFIRSTB", "JBMA", "JKCEMENT", "KFINTECH", "LAURUSLABS",
    "LEMONTREE", "LODHA", "MARICO", "PFC", "PNB", "RBLBANK", "REC",
    "SBICARD", "SRF", "TATAELXSI", "TATACHEM", "TORNTPOWER", "TORNTPHARM",
]

CANDIDATE_LIMIT = 15

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _safe_ticker(s: str) -> str:
    """Convert user ticker to yfinance format."""
    s = str(s).strip().upper()
    if not s:
        return ""
    if s.startswith("^") or s.endswith(".NS") or s.endswith(".BO"):
        return s
    return f"{s}.NS"


def _normalize_key(sym: str) -> str:
    """Strip exchange suffix while preserving index prefix (^)."""
    key = str(sym).strip().upper()
    for suffix in (".NS", ".BO"):
        if key.endswith(suffix):
            return key[: -len(suffix)]
    return key


def _to_float(val, default: float = 0.0) -> float:
    """Safely convert numeric/None/NaN values to float."""
    if val is None:
        return default
    try:
        num = float(val)
        return default if pd.isna(num) else num
    except (TypeError, ValueError):
        return default


def download_data_yf(symbols: list, period="1y"):
    """Download data using yfinance with error handling."""
    if not symbols or yf is None:
        return {}

    data_map = {}
    safe_syms = [t for t in (_safe_ticker(s) for s in symbols) if t]
    if not safe_syms:
        return {}

    batch_size = 30
    for i in range(0, len(safe_syms), batch_size):
        batch = safe_syms[i:i+batch_size]
        try:
            raw = yf.download(batch, period=period, interval="1d", progress=False, auto_adjust=True)
        except Exception as e:
            print(f"      [!] yfinance batch error: {e}")
            continue

        if raw is None or raw.empty:
            continue

        if isinstance(raw.columns, pd.MultiIndex):
            try:
                close_df = raw["Close"]
                for col in close_df.columns:
                    t_key = _normalize_key(col)
                    s = close_df[col].dropna()
                    if not s.empty:
                        data_map[t_key] = pd.DataFrame({"Close": s})
            except Exception as e:
                print(f"      [!] MultiIndex parse error: {e}")
        else:
            if "Close" in raw.columns:
                t_key = _normalize_key(batch[0])
                s = raw["Close"].dropna()
                if not s.empty:
                    data_map[t_key] = pd.DataFrame({"Close": s})

    return data_map


def download_data_nse_mirror(symbols: list, period="1y"):
    """Try to download NSE data from mirrored/alternative sources."""
    data_map = {}
    safe_syms = [_safe_ticker(s) for s in symbols]
    
    # Try Yahoo Finance as alternative
    if yf is not None:
        try:
            ydata = download_data_yf(symbols, period)
            if ydata:
                return ydata
        except Exception as e:
            print(f"      [!] Yahoo fallback error: {e}")
    
    # If yf fails, return empty - caller will use fallback universe
    return {}


def get_rs(close: pd.Series, bench: pd.Series, period=126):
    """Calculate Relative Strength vs Benchmark."""
    if close is None or bench is None or close.empty or bench.empty:
        return 0.0
    
    # Ensure both are 1D Series
    if hasattr(close, "columns") and len(close.columns) > 1:
        close = close.iloc[:, 0]
    if hasattr(bench, "columns") and len(bench.columns) > 1:
        bench = bench.iloc[:, 0]
    
    aligned = pd.concat([close, bench], axis=1, join="inner").dropna()
    if len(aligned) < period + 5:
        return 0.0
    
    s = aligned.iloc[:, 0]
    b = aligned.iloc[:, 1]
    
    try:
        s_ret = (s.iloc[-1] / s.iloc[-period - 1]) - 1
        b_ret = (b.iloc[-1] / b.iloc[-period - 1]) - 1
        return float(s_ret - b_ret)
    except:
        return 0.0


def check_trend(close):
    """Above Both 50 DMA and 200 DMA filter."""
    if close is None or len(close) < 205:
        return False
    if hasattr(close, "columns"):
        close = close.iloc[:, 0]
    ma50 = close.rolling(50).mean().iloc[-1]
    ma200 = close.rolling(200).mean().iloc[-1]
    curr = close.iloc[-1]
    if pd.isna(ma50) or pd.isna(ma200) or pd.isna(curr):
        return False
    return bool((curr > ma50) and (curr > ma200))


def fundamentals_info(ticker: str):
    """Fetch 100x Growth Metrics with safe None/NaN coercion."""
    res = {"rev": 0.0, "roe": 0.0, "de": None, "peg": 0.0, "price": 0.0, "sector": "Other"}
    if yf is None:
        return res
    try:
        t = yf.Ticker(_safe_ticker(ticker))
        info = t.info or {}
        res["rev"] = _to_float(info.get("revenueGrowth"), 0.0)
        res["roe"] = _to_float(info.get("returnOnEquity"), 0.0)
        raw_de = info.get("debtToEquity")
        if raw_de is not None:
            de = _to_float(raw_de, None)
            if de is not None and de > 10:
                de /= 100.0
            res["de"] = de
        res["peg"] = _to_float(info.get("pegRatio"), 0.0)
        res["price"] = _to_float(info.get("currentPrice") or info.get("previousClose"), 0.0)
        res["sector"] = str(info.get("sector") or "Other")
    except Exception as e:
        print(f"      [!] Fundamentals error for {ticker}: {e}")
    return res


def load_universe():
    """Fetch NSE 500 Universe with deduplicated built-in fallback."""
    print("[1/3] Fetching NSE Universe...")

    for url in NSE_LIST_URLS[:2]:
        try:
            r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200 and r.text.strip():
                df = pd.read_csv(pd.io.common.StringIO(r.text))
                sym_col = next((c for c in df.columns if "symbol" in c.lower()), df.columns[0])
                raw_list = df[sym_col].dropna().astype(str).str.strip().str.upper().tolist()
                # Deduplicate while preserving order
                deduped = list(dict.fromkeys(s for s in raw_list if s))
                if deduped:
                    print(f"      NSE 500 loaded ({len(deduped)} unique stocks)")
                    return deduped, "NSE primary"
        except Exception as e:
            print(f"      [!] NSE source failed ({url}): {e}")

    deduped_fb = list(dict.fromkeys(FALLBACK_UNIVERSE))
    print(f"      Using built-in fallback universe ({len(deduped_fb)} stocks)")
    return deduped_fb, "built-in fallback universe"


# --- Main Logic ---
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    print("\n" + "="*60 + "\n100X INDIAN EQUITY AUTO-DISCOVERY ENGINE\n" + "="*60)

    # 1. Load Universe
    universe, source = load_universe()
    print(f"   Universe: {source} ({len(universe)} symbols)")

    # 2. Benchmark & Sector Radar
    print("\n[2/3] Analyzing Sector Momentum...")
    sector_map = download_data_yf(list(SECTOR_INDICES.values()) + ["^NSEI"])
    bench = sector_map.get("^NSEI")
    if bench is None or bench.empty:
        print("      [!] Benchmark ^NSEI data unavailable; RS scores will be 0.0")
        bench = pd.Series(dtype=float)

    sector_ranks = []
    for name, sym in SECTOR_INDICES.items():
        s_close = sector_map.get(sym)
        if s_close is not None and not s_close.empty:
            rs3 = get_rs(s_close, bench, 63)
            rs6 = get_rs(s_close, bench, 126)
            sector_ranks.append({"sector": name, "rs_3m": round(rs3 * 100, 2), "rs_6m": round(rs6 * 100, 2)})

    sector_ranks.sort(key=lambda x: x["rs_6m"], reverse=True)
    top_3_sectors = sector_ranks[:3]
    if not top_3_sectors:
        print("      [!] No sector index data returned.")
    for i, s in enumerate(top_3_sectors, 1):
        print(f"      {i}. {s['sector']:<10} | 3M RS: {s['rs_3m']:>6}% | 6M RS: {s['rs_6m']:>6}%")

    # 3. Candidate Discovery
    print("\n[3/3] Scanning Full-Market for 100x Potential...")
    candidates = []
    batch_size = 30
    processed_count = 0

    scan_limit = 750
    for i in range(0, min(len(universe), scan_limit), batch_size):
        batch = universe[i:i+batch_size]
        batch_map = download_data_yf(batch)

        for ticker in batch:
            close = batch_map.get(_normalize_key(ticker))
            if close is not None and check_trend(close):
                rs6 = get_rs(close, bench, 126)
                if rs6 > 0.10:
                    f = fundamentals_info(ticker)
                    de_ok = (f["de"] is None) or (0.0 <= f["de"] < 1.5)
                    if f["rev"] > 0.10 and f["roe"] > 0.12 and de_ok:
                        candidates.append({
                            "ticker": ticker,
                            "sector": f["sector"],
                            "rs_6m": round(rs6 * 100, 2),
                            "revenue_growth": round(f["rev"] * 100, 1),
                            "roe": round(f["roe"] * 100, 1),
                            "de": round(f["de"], 2) if f["de"] is not None else 0.0,
                            "peg": round(f["peg"], 2),
                            "price": round(f["price"], 2),
                        })
        processed_count += len(batch)
        print(f"      Processed {processed_count} stocks...")

    # Rank and finalize
    candidates.sort(key=lambda x: x["rs_6m"], reverse=True)
    final_picks = candidates[:CANDIDATE_LIMIT]
    for i, p in enumerate(final_picks, 1):
        p["rank"] = i
        print(f"      #{i} {p['ticker']:<12} | {p['sector']:<22} | RS: {p['rs_6m']:>6}% | Price: ₹{p['price']}")

    # 4. Payload Delivery
    payload = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "sectors": top_3_sectors,
        "candidates": final_picks,
    }

    if args.dry_run:
        print("\n[DRY RUN] Payload:\n" + json.dumps(payload, indent=2))
        return

    webhook_url = os.environ.get("SHEET_WEBHOOK_URL")
    if not webhook_url:
        print("\n[!] SHEET_WEBHOOK_URL missing. Skipping send.")
        return

    try:
        r = requests.post(webhook_url, json=payload, timeout=30)
        print(f"\n[+] Webhook Sent. HTTP: {r.status_code}")
        if r.status_code != 200:
            print(f"[!] Unexpected HTTP status: {r.text[:300]}")
            sys.exit(1)
        try:
            body = r.json()
            if not body.get("ok", True):
                print(f"[!] Webhook reported error: {body}")
                sys.exit(1)
            print(f"[+] Webhook OK: {body}")
        except ValueError:
            pass
    except Exception as e:
        print(f"\n[!] Webhook Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()