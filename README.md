# 100x Indian Equity Auto-Discovery Engine (v5.4)

Automated quant-fund-grade scanner for **Nifty Total Market 750** equities, synced weekly to the **100x Model Portfolio - Quarterly Scorecard** Google Sheet.

## Architecture
- **Universe:** Official **Nifty Total Market 750** (`ind_niftytotalmarket_list.csv`), with Nifty 500 + built-in fallback (`SCAN_LIMIT = 750`).
- **Benchmark:** **`HDFCSML250.NS`** (Nifty Smallcap 250), matching `Scorecard!B13`.
- **Liquidity Gate:** `MIN_ADTV_CR = 10.0` (20-day average daily turnover >= ₹10 Cr).
- **Two-Pass Fast Funnel (`~2.5 min` runtime):**
  - **Pass 1:** Vectorized OHLCV screening across all 750 stocks (`ADTV`, `50/200 DMA`, `6M RS > +5%`).
  - **Pass 2:** Deep fundamentals, equity dilution, Screener.in fallback, NSE SHP (best-effort), and Google News RSS intelligence on the **Top 35** momentum leaders.
- **10 Market & Govt-Capex Mega-Trends (`intel_engine.py`):**
  `AI & Data Centers`, `Semiconductors & EMS`, `Automation & Robotics`, `Electricity & Grid`, `CDMO & Pharma`, `New-Age Tech & Startups` (*Zomato/Eternal, Paytm, Meesho, Urban Company*), `Defence`, `Railways`, `Renewables & Solar`, `Water & Infra`.
- **Valuation Handling:** `scanner.py` computes `P/E` and `PEG` for reference **without** hard-blocking high-P/E or turnaround new-age startups. Valuation gating lives in the Google Sheet's own `Valuation Guard` (`Col Y`).

## Key Modules
| File | Purpose |
| :--- | :--- |
| `scanner.py` | Core two-pass Nifty 750 scanner, scorecard classifiers, webhook delivery |
| `intel_engine.py` | Free Google News RSS macro flows, 10 mega-trends, stock catalysts & red-flag kill-switch |
| `nse_governance.py` | Real `yfinance` equity dilution (>5% YoY) + best-effort NSE Shareholding Pattern |
| `screener_fallback.py` | Free polite Screener.in consolidated fallback (`ROCE %`, `P/E`, `Promoter`, `FII/DII`) |
| `readiness_tracker.py` | Indian **Post-Tax** live-deployment gate (`STCG 20.8%` / `LTCG 13.0%` + `0.50%` slippage) |
| `doPost_snippet.gs` | Exact 26-column `Bench_Watchlist` + `Sector_Radar` + `Intel_Radar` Apps Script webhook |
| `tests/test_scanner.py` | Automated CI unit tests (runs before every live GitHub Actions scan) |

## Live Deployment Safety Gate (`PAPER_SHADOW_AUTO`)
Live deployment alerts unlock **only** when ALL 4 pass:
1. **Post-Tax Net CAGR >= 30.0%**
2. **Max Drawdown < 20.0%**
3. **Days Tracked >= 60**
4. **Closed Trades >= 15**

## Schedule
Runs automatically via GitHub Actions (`.github/workflows/auto_scan.yml`) every **Friday at 11:00 UTC (16:30 IST, post-NSE close)** with a strict 10-minute timeout and snapshot artifact upload (`state/latest_scan.json`).
