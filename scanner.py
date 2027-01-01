#!/usr/bin/env python3
"""
100x Indian Equity Auto-Discovery Engine (v4.0 - Nifty 750 + Full Scorecard)
----------------------------------------------------------------------------
Purpose : Automated Python Full-Market (Nifty Total Market 750) & Sector Momentum Scanner.
Target  : NSE Sectoral Trends + 100x-potential Indian stocks matching the
          `100x Model Portfolio - Quarterly Scorecard` (26-column Bench_Watchlist schema).
Output  : JSON Webhook to Google Sheets Apps Script.
Filters : Nifty 750 universe, >= ₹10 Cr 20D ADTV liquidity, Stage-2/200 DMA trend,
          6M RS vs Nifty Smallcap 250 (HDFCSML250.NS), Revenue Growth, OPM, CFO/Debt, ROCE, P/E.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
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
BENCHMARK_SYMBOL = "HDFCSML250.NS"   # Matches Scorecard!B13 (NSE:HDFCSML250)
BENCHMARK_FALLBACK = "^NSEI"
BENCHMARK_LABEL = "NSE:HDFCSML250"

MIN_ADTV_CR = 10.0                   # ₹10 Crore 20-day average daily turnover
MIN_RS_6M = 0.05                     # > +5% 6M relative strength vs benchmark
SCAN_LIMIT = 750                     # Full Nifty Total Market 750 coverage
CANDIDATE_LIMIT = 15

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

# Official Nifty Total Market 750 sources first, then Nifty 500 fallback
NSE_LIST_URLS = [
    ("Nifty Total Market 750 (niftyindices)", "https://www.niftyindices.com/IndexConstituent/ind_niftytotalmarket_list.csv"),
    ("Nifty Total Market 750 (nsearchives)", "https://archives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv"),
    ("Nifty Total Market 750 (nsearchives)", "https://nsearchives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv"),
    ("Nifty 500 fallback (archives)", "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"),
    ("Nifty 500 fallback (nsearchives)", "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"),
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


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _safe_ticker(s: str) -> str:
    """Convert NSE symbol to yfinance format (preserves ^ indices and .NS/.BO)."""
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


def _to_float(val, default=0.0):
    """Safely convert numeric/None/NaN values to float."""
    if val is None:
        return default
    try:
        num = float(val)
        return default if pd.isna(num) else num
    except (TypeError, ValueError):
        return default


def download_data_yf(symbols: list, period: str = "1y") -> dict[str, pd.DataFrame]:
    """Download Close + Volume OHLCV data using yfinance in safe batches."""
    if not symbols or yf is None:
        return {}

    data_map: dict[str, pd.DataFrame] = {}
    safe_syms = [t for t in (_safe_ticker(s) for s in symbols) if t]
    if not safe_syms:
        return {}

    batch_size = 30
    for i in range(0, len(safe_syms), batch_size):
        batch = safe_syms[i : i + batch_size]
        try:
            raw = yf.download(
                batch,
                period=period,
                interval="1d",
                progress=False,
                auto_adjust=True,
                threads=True,
            )
        except Exception as e:
            print(f"      [!] yfinance batch error: {e}")
            continue

        if raw is None or raw.empty:
            continue

        if isinstance(raw.columns, pd.MultiIndex):
            try:
                close_df = raw["Close"]
                vol_df = raw["Volume"] if "Volume" in raw.columns.get_level_values(0) else None
                for col in close_df.columns:
                    t_key = _normalize_key(col)
                    c = close_df[col].dropna()
                    if c.empty:
                        continue
                    frame = pd.DataFrame({"Close": c})
                    if vol_df is not None and col in vol_df.columns:
                        frame["Volume"] = vol_df[col].reindex(c.index).fillna(0.0)
                    else:
                        frame["Volume"] = 0.0
                    data_map[t_key] = frame
            except Exception as e:
                print(f"      [!] MultiIndex parse error: {e}")
        else:
            if "Close" in raw.columns:
                t_key = _normalize_key(batch[0])
                c = raw["Close"].dropna()
                if not c.empty:
                    frame = pd.DataFrame({"Close": c})
                    if "Volume" in raw.columns:
                        frame["Volume"] = raw["Volume"].reindex(c.index).fillna(0.0)
                    else:
                        frame["Volume"] = 0.0
                    data_map[t_key] = frame

    return data_map


def _extract_close(df) -> pd.Series:
    if df is None:
        return pd.Series(dtype=float)
    if isinstance(df, pd.DataFrame):
        if "Close" in df.columns:
            return df["Close"].dropna()
        return df.iloc[:, 0].dropna()
    return df.dropna()


def calc_adtv_cr(df: pd.DataFrame, window: int = 20) -> float:
    """Calculate average daily turnover value (₹ Crore) over last `window` trading days."""
    if df is None or not isinstance(df, pd.DataFrame) or "Volume" not in df.columns:
        return 0.0
    sub = df[["Close", "Volume"]].dropna().tail(window)
    if sub.empty:
        return 0.0
    turnover = (sub["Close"] * sub["Volume"]).mean()
    return float(turnover / 1e7) if not pd.isna(turnover) else 0.0


def get_rs(close_obj, bench_obj, period: int = 126) -> float:
    """Calculate Relative Strength (excess return) vs benchmark."""
    close = _extract_close(close_obj)
    bench = _extract_close(bench_obj)
    if close.empty or bench.empty:
        return 0.0

    aligned = pd.concat([close, bench], axis=1, join="inner").dropna()
    if len(aligned) < period + 5:
        return 0.0

    s = aligned.iloc[:, 0]
    b = aligned.iloc[:, 1]
    try:
        s_ret = (s.iloc[-1] / s.iloc[-period - 1]) - 1
        b_ret = (b.iloc[-1] / b.iloc[-period - 1]) - 1
        return float(s_ret - b_ret)
    except Exception:
        return 0.0


def classify_dma_trend(df: pd.DataFrame) -> str:
    """Exact sheet enum: 'Above Both' | 'Above 200' | 'Below Both'."""
    close = _extract_close(df)
    if len(close) < 205:
        return "Below Both"
    ma50 = close.rolling(50).mean().iloc[-1]
    ma200 = close.rolling(200).mean().iloc[-1]
    curr = close.iloc[-1]
    if pd.isna(ma50) or pd.isna(ma200) or pd.isna(curr):
        return "Below Both"
    if curr > ma50 and curr > ma200:
        return "Above Both"
    if curr > ma200:
        return "Above 200"
    return "Below Both"


def classify_rs_label(rs6: float) -> str:
    """Exact sheet enum: 'Beat' | 'Inline' | 'Lag'."""
    if rs6 > 0.05:
        return "Beat"
    if rs6 >= -0.05:
        return "Inline"
    return "Lag"


def classify_volume_vcp(df: pd.DataFrame) -> str:
    """Exact sheet enum: 'Breakout' | 'Normal' | 'Distribution'."""
    if df is None or not isinstance(df, pd.DataFrame) or "Volume" not in df.columns:
        return "Normal"
    sub = df[["Close", "Volume"]].dropna()
    if len(sub) < 60:
        return "Normal"
    close = sub["Close"]
    vol = sub["Volume"]
    avg_vol_20 = vol.iloc[-25:-5].mean() if len(vol) >= 25 else vol.mean()
    last_vol_5 = vol.iloc[-5:].mean()
    curr = close.iloc[-1]
    ma50 = close.rolling(50).mean().iloc[-1]
    high_52w = close.tail(252).max()
    ret_5d = (curr / close.iloc[-6] - 1.0) if len(close) >= 6 and close.iloc[-6] > 0 else 0.0

    if avg_vol_20 > 0 and last_vol_5 >= 1.5 * avg_vol_20:
        if curr >= 0.92 * high_52w and curr > ma50:
            return "Breakout"
        if curr < ma50 and ret_5d < -0.03:
            return "Distribution"
    return "Normal"


def classify_opm(opm) -> str:
    """Exact sheet enum: 'High' (>=15%) | 'Mid' (10-15%) | 'Low' (<10%)."""
    if opm is None:
        return ""
    if opm >= 0.15:
        return "High"
    if opm >= 0.10:
        return "Mid"
    return "Low"


def classify_cfo_debt(cfo, de) -> str:
    """Exact sheet enum: 'Strong' | 'Avg' | 'Weak'."""
    if cfo is None and de is None:
        return ""
    cfo_pos = (cfo is not None and cfo > 0)
    de_low = (de is not None and 0.0 <= de < 0.5)
    de_ok = (de is None or (0.0 <= de < 1.0))
    if cfo_pos and de_low:
        return "Strong"
    if cfo_pos and de_ok:
        return "Avg"
    if cfo is None and de_low:
        return "Avg"
    return "Weak"


def compute_roce(ticker_obj) -> float | None:
    """Compute ROCE = EBIT / (Total Assets - Current Liabilities) from yfinance statements."""
    try:
        fin = ticker_obj.financials
        bs = ticker_obj.balance_sheet
        if fin is None or fin.empty or bs is None or bs.empty:
            return None

        ebit = None
        for row_name in ("EBIT", "Operating Income", "Operating Profit"):
            if row_name in fin.index:
                val = _to_float(fin.loc[row_name].iloc[0], None)
                if val is not None:
                    ebit = val
                    break

        total_assets = None
        for row_name in ("Total Assets",):
            if row_name in bs.index:
                val = _to_float(bs.loc[row_name].iloc[0], None)
                if val is not None:
                    total_assets = val
                    break

        curr_liab = None
        for row_name in ("Current Liabilities", "Total Current Liabilities"):
            if row_name in bs.index:
                val = _to_float(bs.loc[row_name].iloc[0], None)
                if val is not None:
                    curr_liab = val
                    break

        if ebit is None or total_assets is None or curr_liab is None:
            return None
        cap_employed = total_assets - curr_liab
        if cap_employed <= 0:
            return None
        roce = ebit / cap_employed
        return round(float(roce), 4)
    except Exception:
        return None


def fundamentals_info(ticker: str) -> dict:
    """Fetch full 100x scorecard fundamentals with safe None/NaN coercion."""
    res = {
        "company": ticker,
        "rev": None,
        "opm": None,
        "opm_status": "",
        "cfo": None,
        "de": None,
        "cfo_debt": "",
        "roce": None,
        "pe": None,
        "peg": None,
        "price": 0.0,
        "sector": "Other",
    }
    if yf is None:
        return res
    try:
        t = yf.Ticker(_safe_ticker(ticker))
        info = t.info or {}
        res["company"] = str(info.get("shortName") or info.get("longName") or ticker).strip()
        rev = _to_float(info.get("revenueGrowth"), None)
        res["rev"] = round(rev, 4) if rev is not None else None

        opm = _to_float(info.get("operatingMargins"), None)
        res["opm"] = round(opm, 4) if opm is not None else None
        res["opm_status"] = classify_opm(opm)

        cfo = _to_float(info.get("operatingCashflow"), None)
        res["cfo"] = cfo

        raw_de = info.get("debtToEquity")
        de = None
        if raw_de is not None:
            de = _to_float(raw_de, None)
            if de is not None and de > 10:
                de /= 100.0
        res["de"] = round(de, 2) if de is not None else None
        res["cfo_debt"] = classify_cfo_debt(cfo, de)

        pe = _to_float(info.get("trailingPE"), None)
        res["pe"] = round(pe, 2) if pe is not None and pe > 0 else None

        peg = _to_float(info.get("pegRatio"), None)
        res["peg"] = round(peg, 2) if peg is not None else None

        res["price"] = _to_float(info.get("currentPrice") or info.get("previousClose"), 0.0)
        res["sector"] = str(info.get("sector") or "Other")

        res["roce"] = compute_roce(t)
    except Exception as e:
        print(f"      [!] Fundamentals error for {ticker}: {e}")
    return res


def load_universe() -> tuple[list[str], str]:
    """Fetch Nifty Total Market 750 universe with Nifty 500 and built-in fallbacks."""
    print("[1/3] Fetching Nifty Total Market 750 Universe...")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/csv,text/plain,*/*",
    }

    for label, url in NSE_LIST_URLS:
        try:
            r = requests.get(url, timeout=15, headers=headers)
            if r.status_code == 200 and r.text.strip() and "symbol" in r.text.lower()[:300]:
                df = pd.read_csv(pd.io.common.StringIO(r.text))
                sym_col = next((c for c in df.columns if "symbol" in c.lower()), df.columns[0])
                raw_list = df[sym_col].dropna().astype(str).str.strip().str.upper().tolist()
                deduped = list(dict.fromkeys(s for s in raw_list if s and s != "DUMMYHDLVR"))
                if len(deduped) >= 100:
                    print(f"      Loaded {len(deduped)} unique stocks from {label}")
                    return deduped, label
        except Exception as e:
            print(f"      [!] Source failed ({label}): {e}")

    deduped_fb = list(dict.fromkeys(FALLBACK_UNIVERSE))
    print(f"      Using built-in fallback universe ({len(deduped_fb)} stocks)")
    return deduped_fb, "built-in fallback universe"


# --- Main Logic ---
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    print("\n" + "=" * 64)
    print("100X INDIAN EQUITY AUTO-DISCOVERY ENGINE (NIFTY 750 | ADTV >= ₹10 Cr)")
    print("=" * 64)

    # 1. Load Universe
    universe, source = load_universe()
    print(f"   Universe: {source} ({len(universe)} symbols)")

    # 2. Benchmark & Sector Radar
    print("\n[2/3] Analyzing Sector Momentum & Smallcap 250 Benchmark...")
    idx_symbols = list(SECTOR_INDICES.values()) + [BENCHMARK_SYMBOL, BENCHMARK_FALLBACK]
    sector_map = download_data_yf(idx_symbols)

    bench_key = _normalize_key(BENCHMARK_SYMBOL)
    bench = sector_map.get(bench_key)
    active_bench = BENCHMARK_LABEL
    if bench is None or bench.empty:
        print(f"      [!] {BENCHMARK_SYMBOL} unavailable; falling back to {BENCHMARK_FALLBACK}")
        bench = sector_map.get(BENCHMARK_FALLBACK, pd.DataFrame())
        active_bench = BENCHMARK_FALLBACK

    sector_ranks = []
    for name, sym in SECTOR_INDICES.items():
        s_df = sector_map.get(sym)
        if s_df is not None and not s_df.empty:
            rs3 = get_rs(s_df, bench, 63)
            rs6 = get_rs(s_df, bench, 126)
            sector_ranks.append({
                "sector": name,
                "rs_3m": round(rs3 * 100, 2),
                "rs_6m": round(rs6 * 100, 2),
            })

    sector_ranks.sort(key=lambda x: x["rs_6m"], reverse=True)
    top_3_sectors = sector_ranks[:3]
    if not top_3_sectors:
        print("      [!] No sector index data returned.")
    for i, s in enumerate(top_3_sectors, 1):
        print(f"      {i}. {s['sector']:<10} | 3M RS: {s['rs_3m']:>6}% | 6M RS: {s['rs_6m']:>6}%")

    # 3. Candidate Discovery (Nifty 750, ₹10 Cr ADTV, Trend + RS pre-filter)
    print(f"\n[3/3] Scanning up to {min(len(universe), SCAN_LIMIT)} stocks (ADTV >= ₹{MIN_ADTV_CR:.0f} Cr)...")
    candidates = []
    batch_size = 30
    processed_count = 0
    liquidity_passed = 0
    tech_passed = 0

    for i in range(0, min(len(universe), SCAN_LIMIT), batch_size):
        batch = universe[i : i + batch_size]
        batch_map = download_data_yf(batch)

        for ticker in batch:
            df = batch_map.get(_normalize_key(ticker))
            if df is None or df.empty:
                continue

            adtv_cr = calc_adtv_cr(df, window=20)
            if adtv_cr < MIN_ADTV_CR:
                continue
            liquidity_passed += 1

            dma_trend = classify_dma_trend(df)
            if dma_trend == "Below Both":
                continue

            rs6 = get_rs(df, bench, 126)
            if rs6 <= MIN_RS_6M:
                continue
            tech_passed += 1

            vol_vcp = classify_volume_vcp(df)
            rs_label = classify_rs_label(rs6)
            f = fundamentals_info(ticker)

            # Reject clearly broken fundamentals (keep None so Pending Fundamentals works honestly)
            if f["rev"] is not None and f["rev"] < 0.10:
                continue
            if f["de"] is not None and not (0.0 <= f["de"] < 1.5):
                continue

            price = f["price"] if f["price"] > 0 else float(_extract_close(df).iloc[-1])
            candidates.append({
                "ticker": ticker,
                "nse_ticker": f"NSE:{ticker}",
                "company": f["company"],
                "sector": f["sector"],
                "price": round(price, 2),
                "adtv_cr": round(adtv_cr, 2),
                "rs_6m": round(rs6 * 100, 2),
                # Exact 26-column Scorecard / Bench_Watchlist fields
                "rev_growth_dec": f["rev"],                       # Col D (decimal: 0.26 = 26%)
                "revenue_growth": round(f["rev"] * 100, 1) if f["rev"] is not None else "",
                "opm_status": f["opm_status"],                    # Col E
                "order_book": "",                                 # Col F (manual/filing parser — never fake)
                "cfo_debt": f["cfo_debt"],                        # Col G
                "roce_dec": f["roce"],                            # Col H (decimal: 0.22 = 22%)
                "dma_trend": dma_trend,                           # Col I
                "rs_vs_smallcap": rs_label,                       # Col J
                "volume_vcp": vol_vcp,                            # Col K
                "promoter_pledge": "",                            # Col L (NSE SHP required)
                "fii_dii": "",                                    # Col M (NSE SHP required)
                "dilution_audit": "",                             # Col N (NSE filing required)
                "kill_switch": "No",                              # Col O
                "pe_ratio": f["pe"],                              # Col X
                "de": f["de"],
                "peg": f["peg"],
            })

        processed_count += len(batch)
        print(f"      Processed {processed_count}/{min(len(universe), SCAN_LIMIT)} (ADTV ok: {liquidity_passed}, Tech ok: {tech_passed})...")

    # Rank by 6M RS vs Smallcap 250
    candidates.sort(key=lambda x: x["rs_6m"], reverse=True)
    final_picks = candidates[:CANDIDATE_LIMIT]
    for i, p in enumerate(final_picks, 1):
        p["rank"] = i
        rev_str = f"{p['revenue_growth']}%" if p["revenue_growth"] != "" else "N/A"
        roce_str = f"{round(p['roce_dec']*100,1)}%" if p["roce_dec"] is not None else "N/A"
        pe_str = str(p["pe_ratio"]) if p["pe_ratio"] is not None else "N/A"
        print(
            f"      #{i:<2} {p['ticker']:<12} | {p['dma_trend']:<10} | RS: {p['rs_6m']:>6}% "
            f"| ADTV: ₹{p['adtv_cr']:>6.1f}Cr | Rev: {rev_str:<6} | ROCE: {roce_str:<6} | P/E: {pe_str}"
        )

    # 4. Payload Delivery
    payload = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "benchmark": active_bench,
        "universe_source": source,
        "universe_count": len(universe),
        "min_adtv_cr": MIN_ADTV_CR,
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