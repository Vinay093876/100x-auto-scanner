#!/usr/bin/env python3
"""
100x Indian Equity Auto-Discovery Engine (v5.0 - Quant-Fund Edition)
--------------------------------------------------------------------
- Universe      : Nifty Total Market 750 (with Nifty 500 & built-in fallbacks)
- Benchmark     : Nifty Smallcap 250 (HDFCSML250.NS)
- Liquidity     : >= ₹10 Cr 20-day ADTV
- Fundamentals  : Rev Growth, OPM, CFO & Debt, ROCE (EBIT / CE), P/E, PEG
- Governance    : Share Dilution (>5% YoY check) + best-effort NSE Shareholding Pattern
- Intelligence  : Government Capex/Policy Themes + FII/DII Macro Flows + Stock News & Red-Flag Kill-Switch
- Readiness Gate: Indian POST-TAX CAGR >= 30.0% & MaxDD < 20.0% & >= 60 days & >= 15 closed trades
                  (remains PAPER_SHADOW_AUTO until ALL gates pass)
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

from intel_engine import scan_govt_themes, scan_macro_flows, scan_stock_news
from nse_governance import NSESession, check_share_dilution
from readiness_tracker import evaluate_readiness
from screener_fallback import fetch_screener_fallback

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
BENCHMARK_SYMBOL = "HDFCSML250.NS"   # Matches Scorecard!B13 (NSE:HDFCSML250)
BENCHMARK_FALLBACK = "^NSEI"
BENCHMARK_LABEL = "NSE:HDFCSML250"

MIN_ADTV_CR = 10.0                   # ₹10 Crore 20-day average daily turnover
MIN_RS_6M = 0.05                     # > +5% 6M relative strength vs benchmark
SCAN_LIMIT = 750                     # Full Nifty Total Market 750 coverage
DEEP_SCAN_LIMIT = 35                 # Pass-2 deep fundamental/news cap (fast <2 min runtime)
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

NSE_LIST_URLS = [
    ("Nifty Total Market 750 (niftyindices)", "https://www.niftyindices.com/IndexConstituent/ind_niftytotalmarket_list.csv"),
    ("Nifty Total Market 750 (nsearchives)", "https://archives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv"),
    ("Nifty Total Market 750 (nsearchives)", "https://nsearchives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv"),
    ("Nifty 500 fallback (archives)", "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"),
    ("Nifty 500 fallback (nsearchives)", "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"),
]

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
        if "Total Assets" in bs.index:
            total_assets = _to_float(bs.loc["Total Assets"].iloc[0], None)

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
        return round(float(ebit / cap_employed), 4)
    except Exception:
        return None


def fundamentals_and_governance(ticker: str, nse_session: NSESession) -> dict:
    """Fetch fundamentals + real share dilution + best-effort NSE shareholding pattern."""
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
        "dilution_audit": "",
        "promoter_pledge": "",
        "fii_dii": "",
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
        res["dilution_audit"] = check_share_dilution(t)

        shp = nse_session.fetch_shp_governance(ticker)
        res["promoter_pledge"] = shp.get("promoter_pledge", "")
        res["fii_dii"] = shp.get("fii_dii", "")

        # Screener.in free fallback for any still-missing Indian metrics
        if (
            res["roce"] is None
            or res["pe"] is None
            or not res["promoter_pledge"]
            or not res["fii_dii"]
        ):
            sc = fetch_screener_fallback(ticker)
            if res["roce"] is None and sc["roce_dec"] is not None:
                res["roce"] = sc["roce_dec"]
            if res["pe"] is None and sc["pe_ratio"] is not None:
                res["pe"] = sc["pe_ratio"]
            if not res["promoter_pledge"] and sc["promoter_pledge"]:
                res["promoter_pledge"] = sc["promoter_pledge"]
            if not res["fii_dii"] and sc["fii_dii"]:
                res["fii_dii"] = sc["fii_dii"]
    except Exception as e:
        print(f"      [!] Fundamentals error for {ticker}: {e}")
    return res


def load_universe() -> tuple[list[str], str]:
    """Fetch Nifty Total Market 750 universe with Nifty 500 and built-in fallbacks."""
    print("[1/4] Fetching Nifty Total Market 750 Universe...")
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-news", action="store_true")
    args = parser.parse_args()

    print("\n" + "=" * 68)
    print("100X QUANT-FUND AUTO-DISCOVERY ENGINE v5.0 (NIFTY 750 | ADTV >= ₹10 Cr)")
    print("=" * 68)

    # 1. Universe
    universe, source = load_universe()
    print(f"   Universe: {source} ({len(universe)} symbols)")

    # 2. Macro, Govt Capex Themes & FII/DII News Radar
    govt_themes = []
    macro_flows = {"sentiment": "Skipped", "headline_count": 0}
    if not args.skip_news:
        print("\n[2/4] Scanning Government Capex Themes & FII/DII Flows (RSS)...")
        govt_themes = scan_govt_themes()
        macro_flows = scan_macro_flows()
        print(f"      Macro / FII-DII Flow Sentiment: {macro_flows['sentiment']}")
        for t in govt_themes[:3]:
            print(f"      Theme: {t['theme']:<18} | Score: {t['theme_score']:>3} | Headlines: {t['headline_count']}")

    # 3. Benchmark & Sector Radar
    print("\n[3/4] Analyzing Sector Momentum & Smallcap 250 Benchmark...")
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
    for i, s in enumerate(top_3_sectors, 1):
        print(f"      {i}. {s['sector']:<10} | 3M RS: {s['rs_3m']:>6}% | 6M RS: {s['rs_6m']:>6}%")

    # 4. Two-Pass Candidate Discovery (Fast <2 min runtime)
    print(f"\n[4/4] Pass 1: Screening up to {min(len(universe), SCAN_LIMIT)} stocks (ADTV >= ₹{MIN_ADTV_CR:.0f} Cr)...")
    shortlist = []
    batch_size = 50
    processed_count = 0
    liquidity_passed = 0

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

            shortlist.append({
                "ticker": ticker,
                "adtv_cr": adtv_cr,
                "dma_trend": dma_trend,
                "rs6": rs6,
                "vol_vcp": classify_volume_vcp(df),
                "last_close": float(_extract_close(df).iloc[-1]),
            })

        processed_count += len(batch)
        print(f"      Pass 1: {processed_count}/{min(len(universe), SCAN_LIMIT)} (ADTV ok: {liquidity_passed}, Tech ok: {len(shortlist)})...")

    shortlist.sort(key=lambda x: x["rs6"], reverse=True)
    deep_targets = shortlist[:DEEP_SCAN_LIMIT]
    print(f"\n      Pass 2: Deep fundamentals/governance/news scan on Top {len(deep_targets)} leaders...")

    nse_session = NSESession()
    candidates = []
    top_sector_names = {s["sector"].lower() for s in top_3_sectors}

    for item in deep_targets:
        ticker = item["ticker"]
        rs6 = item["rs6"]
        f = fundamentals_and_governance(ticker, nse_session)

        if f["rev"] is not None and f["rev"] < 0.10:
            continue
        if f["de"] is not None and not (0.0 <= f["de"] < 1.5):
            continue

        # Strict Valuation Guard (aligned with Scorecard Col Y Bubble rules)
        eff_peg = None
        if f["pe"] is not None:
            if f["pe"] > 100.0:
                continue
            if f["rev"] is not None and f["rev"] > 0:
                eff_peg = round(f["pe"] / (f["rev"] * 100.0), 2)
                if eff_peg > 2.5:
                    continue

        in_hot_sector = any(ts in f["sector"].lower() for ts in top_sector_names if ts)

        news = {"news_score": 50, "catalyst_hits": 0, "order_win_signal": False, "red_flag_count": 0, "red_flag_headline": ""}
        if not args.skip_news:
            news = scan_stock_news(ticker, f["company"])

        kill_switch = "Yes" if news["red_flag_count"] > 0 else "No"
        price = f["price"] if f["price"] > 0 else item["last_close"]

        candidates.append({
            "ticker": ticker,
            "nse_ticker": f"NSE:{ticker}",
            "company": f["company"],
            "sector": f["sector"],
            "hot_sector": in_hot_sector,
            "price": round(price, 2),
            "adtv_cr": round(item["adtv_cr"], 2),
            "rs_6m": round(rs6 * 100, 2),
            "rev_growth_dec": f["rev"],                       # Col D (decimal)
            "revenue_growth": round(f["rev"] * 100, 1) if f["rev"] is not None else "",
            "opm_status": f["opm_status"],                    # Col E
            "order_book": "",                                 # Col F (exact value from filings only)
            "order_win_signal": news["order_win_signal"],     # News hint for Col F review
            "cfo_debt": f["cfo_debt"],                        # Col G
            "roce_dec": f["roce"],                            # Col H (decimal)
            "dma_trend": item["dma_trend"],                   # Col I
            "rs_vs_smallcap": classify_rs_label(rs6),         # Col J
            "volume_vcp": item["vol_vcp"],                    # Col K
            "promoter_pledge": f["promoter_pledge"],          # Col L (NSE SHP / Screener fallback)
            "fii_dii": f["fii_dii"],                          # Col M (NSE SHP / Screener fallback)
            "dilution_audit": f["dilution_audit"],            # Col N (real share count YoY check)
            "kill_switch": kill_switch,                       # Col O (news red-flag check)
            "pe_ratio": f["pe"],                              # Col X
            "de": f["de"],
            "peg": eff_peg if eff_peg is not None else f["peg"],
            "news_score": news["news_score"],
            "catalyst_hits": news["catalyst_hits"],
            "red_flag_headline": news["red_flag_headline"],
        })

    # Composite ranking: 6M RS + hot-sector boost + news interest + valuation bonus (red-flagged demoted)
    def _rank_key(x):
        ks_ok = 0 if x["kill_switch"] == "No" else -1
        sector_boost = 5.0 if x.get("hot_sector") else 0.0
        news_boost = (x["news_score"] - 50) * 0.15
        peg_val = x.get("peg")
        val_boost = 4.0 if (peg_val is not None and 0 < peg_val <= 1.5) else (-3.0 if (peg_val is not None and peg_val > 2.0) else 0.0)
        return (ks_ok, x["rs_6m"] + sector_boost + news_boost + val_boost)

    candidates.sort(key=_rank_key, reverse=True)
    final_picks = candidates[:CANDIDATE_LIMIT]
    for i, p in enumerate(final_picks, 1):
        p["rank"] = i
        print(
            f"      #{i:<2} {p['ticker']:<12} | {p['dma_trend']:<10} | RS: {p['rs_6m']:>6}% "
            f"| News: {p['news_score']:>3} | KS: {p['kill_switch']:<3} | ADTV: ₹{p['adtv_cr']:>6.1f}Cr"
        )

    readiness = evaluate_readiness("state/shadow_state.json")
    print(
        f"\n[GATE] Status: {readiness['status']} | Days: {readiness['days_tracked']}/{readiness['min_days_required']} "
        f"| Post-Tax CAGR: {readiness['post_tax_cagr_pct']}% (target >= {readiness['target_cagr_pct']}%) "
        f"| MaxDD: {readiness['max_drawdown_pct']}% (limit < {readiness['max_allowed_dd_pct']}%)"
    )

    payload = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "version": "5.0",
        "benchmark": active_bench,
        "universe_source": source,
        "universe_count": len(universe),
        "min_adtv_cr": MIN_ADTV_CR,
        "macro_flows": macro_flows,
        "govt_themes": govt_themes,
        "readiness_gate": readiness,
        "sectors": top_3_sectors,
        "candidates": final_picks,
    }

    os.makedirs("state", exist_ok=True)
    with open("state/latest_scan.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    if args.dry_run:
        print("\n[DRY RUN] Saved snapshot to state/latest_scan.json")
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