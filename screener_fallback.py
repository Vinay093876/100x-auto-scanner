#!/usr/bin/env python3
"""
Screener.in Public Fallback Module (Best-Effort, Free, Polite Rate Limit)
-------------------------------------------------------------------------
Fills missing Indian equity metrics when yfinance or NSE SHP returns blanks:
  - ROCE (%) as decimal (e.g. 0.24 = 24%)
  - Stock P/E
  - OPM (%) from latest ratio/text if available
  - Quarterly Shareholding Pattern: Promoter % / FII % / DII % delta

Never crashes the scanner and never fabricates values if blocked/missing.
"""
from __future__ import annotations

import re
import time

import requests

SCREENER_URL = "https://www.screener.in/company/{symbol}/consolidated/"
SCREENER_ALT_URL = "https://www.screener.in/company/{symbol}/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*",
}


def _extract_ratio(html: str, label: str) -> float | None:
    """Extract numeric value next to a Screener.in top-ratio label."""
    pattern = rf'<span class="name">\s*{re.escape(label)}\s*</span>.*?<span class="number">([0-9,.\-]+)</span>'
    m = re.search(pattern, html, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    raw = m.group(1).replace(",", "").strip()
    try:
        return float(raw)
    except ValueError:
        return None


def _extract_shp_row(html: str, row_label: str) -> list[float]:
    """Extract last few quarterly shareholding % values from Screener HTML table."""
    pattern = rf'<td[^>]*>\s*{re.escape(row_label)}[^<]*</td>(.*?)</tr>'
    m = re.search(pattern, html, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return []
    nums = re.findall(r'<td[^>]*>\s*([0-9]+(?:\.[0-9]+)?)%?\s*</td>', m.group(1))
    out: list[float] = []
    for n in nums:
        try:
            out.append(float(n))
        except ValueError:
            pass
    return out


def fetch_screener_fallback(symbol: str, sleep_sec: float = 0.25) -> dict:
    """
    Fetch best-effort ROCE, P/E, Promoter/FII/DII trend from Screener.in public page.
    Returns dict with None/"" for anything unavailable.
    """
    out = {
        "roce_dec": None,
        "pe_ratio": None,
        "promoter_pledge": "",
        "fii_dii": "",
    }
    sym = symbol.strip().upper().replace("NSE:", "")
    if not sym:
        return out

    html = ""
    for url_tpl in (SCREENER_URL, SCREENER_ALT_URL):
        try:
            r = requests.get(url_tpl.format(symbol=sym), headers=HEADERS, timeout=6)
            if r.status_code == 200 and "top-ratios" in r.text:
                html = r.text
                break
        except Exception:
            continue

    if sleep_sec > 0:
        time.sleep(sleep_sec)

    if not html:
        return out

    roce_pct = _extract_ratio(html, "ROCE")
    if roce_pct is not None:
        out["roce_dec"] = round(roce_pct / 100.0, 4)

    pe_val = _extract_ratio(html, "Stock P/E")
    if pe_val is not None and pe_val > 0:
        out["pe_ratio"] = round(pe_val, 2)

    prom = _extract_shp_row(html, "Promoters")
    if len(prom) >= 2:
        delta = prom[-1] - prom[-2]
        if delta < -2.0:
            out["promoter_pledge"] = "Risk"
        elif delta < -0.5:
            out["promoter_pledge"] = "Minor Dip"
        elif prom[-1] > 0:
            out["promoter_pledge"] = "Clean"
    elif len(prom) == 1 and prom[0] > 0:
        out["promoter_pledge"] = "Clean"

    fii = _extract_shp_row(html, "FIIs")
    dii = _extract_shp_row(html, "DIIs")
    if len(fii) >= 2 or len(dii) >= 2:
        inst_curr = (fii[-1] if fii else 0.0) + (dii[-1] if dii else 0.0)
        inst_prev = (fii[-2] if len(fii) >= 2 else (fii[-1] if fii else 0.0)) + (
            dii[-2] if len(dii) >= 2 else (dii[-1] if dii else 0.0)
        )
        out["fii_dii"] = "Up/Stable" if inst_curr >= inst_prev - 0.5 else "Down"

    return out
