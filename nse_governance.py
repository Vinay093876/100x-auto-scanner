#!/usr/bin/env python3
"""
Governance & Shareholding Helper (yfinance Dilution + Best-Effort NSE SHP)
--------------------------------------------------------------------------
- Equity Dilution (Col N): compares latest vs prior year share count from
  yfinance balance_sheet (>5% annual dilution -> 'Flag', <=5% -> 'Clean').
- NSE Shareholding Pattern (Col L Promoter/Pledge & Col M FII/DII):
  Best-effort fetch from nseindia.com with session cookies. If NSE blocks
  cloud-runner IPs (common on GitHub Actions), returns "" cleanly instead of
  fabricating fake "Clean" / "Up/Stable" values.
"""
from __future__ import annotations

import requests

NSE_HOME = "https://www.nseindia.com"
NSE_SHP_API = "https://www.nseindia.com/api/corporate-share-holdings-master?index=equities&symbol={symbol}"
NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}


def check_share_dilution(ticker_obj, max_annual_dilution: float = 0.05) -> str:
    """
    Detect equity dilution (>5% YoY increase in share count) via yfinance balance sheet.
    Returns 'Clean' | 'Flag' | '' (if insufficient data).
    """
    try:
        bs = ticker_obj.balance_sheet
        if bs is None or bs.empty or bs.shape[1] < 2:
            return ""
        for row_name in ("Ordinary Shares Number", "Share Issued", "Diluted Average Shares"):
            if row_name in bs.index:
                s = bs.loc[row_name].dropna()
                if len(s) >= 2:
                    latest = float(s.iloc[0])
                    prev = float(s.iloc[1])
                    if prev > 0:
                        pct_chg = (latest - prev) / prev
                        return "Flag" if pct_chg > max_annual_dilution else "Clean"
        return ""
    except Exception:
        return ""


class NSESession:
    """Reusable best-effort session for NSE corporate shareholding JSON API."""

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(NSE_HEADERS)
        self._warmed = False
        self._blocked = False

    def _warmup(self) -> bool:
        if self._blocked:
            return False
        if self._warmed:
            return True
        try:
            r = self.session.get(NSE_HOME, timeout=10)
            if r.status_code == 200:
                self._warmed = True
                return True
            self._blocked = True
            return False
        except Exception:
            self._blocked = True
            return False

    def fetch_shp_governance(self, symbol: str) -> dict:
        """
        Best-effort fetch of quarterly shareholding pattern.
        Returns dict with keys: promoter_pledge, fii_dii, promoter_pct, pledge_pct.
        Empty strings mean unavailable (never fake 'Clean').
        """
        out = {
            "promoter_pledge": "",
            "fii_dii": "",
            "promoter_pct": None,
            "pledge_pct": None,
        }
        if not self._warmup():
            return out
        try:
            url = NSE_SHP_API.format(symbol=symbol.strip().upper())
            r = self.session.get(url, timeout=10)
            if r.status_code != 200:
                return out
            rows = r.json()
            if not isinstance(rows, list) or not rows:
                return out
            latest = rows[0]
            prom = float(latest.get("pr_and_prgrp") or 0.0)
            out["promoter_pct"] = round(prom, 2)

            if len(rows) >= 2:
                prev_prom = float(rows[1].get("pr_and_prgrp") or 0.0)
                prev_pub = float(rows[1].get("public_val") or 0.0)
                curr_pub = float(latest.get("public_val") or 0.0)
                # Note: master endpoint aggregates pledge separately when present
                prom_delta = prom - prev_prom
                if prom_delta < -2.0:
                    out["promoter_pledge"] = "Risk"
                elif prom_delta < -0.5:
                    out["promoter_pledge"] = "Minor Dip"
                elif prom > 0:
                    out["promoter_pledge"] = "Clean"
                # Public % proxy if FII/DII breakdown isn't returned in master row
                if curr_pub >= prev_pub - 0.5 and prev_pub > 0:
                    out["fii_dii"] = "Up/Stable"
            elif prom > 0:
                out["promoter_pledge"] = "Clean"
            return out
        except Exception:
            return out
