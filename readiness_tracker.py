#!/usr/bin/env python3
"""
Post-Tax Live-Readiness Tracker (Quant-Fund Shadow Gate)
--------------------------------------------------------
Tracks paper/shadow portfolio equity & evaluates Indian POST-TAX Live Readiness:
  - Post-Tax Net CAGR >= 30.0% (after STCG 20% + 4% cess / LTCG 12.5% + 4% cess + 0.50% slippage)
  - Max Drawdown < 20.0%
  - Days Tracked >= 60 (minimum 2 months of live forward paper data)
  - Closed Trades >= 15 (prevents premature promotion from tiny sample)

Until ALL gates pass, status stays `PAPER_SHADOW_AUTO`.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

TARGET_POST_TAX_CAGR = 30.0
MAX_ALLOWED_DD = 20.0
MIN_TRACKING_DAYS = 60
MIN_CLOSED_TRADES = 15

ROUND_TRIP_COST_PCT = 0.005       # 0.50% brokerage + STT + DP + impact cost
STCG_EFFECTIVE_RATE = 0.20 * 1.04 # 20.8% (20% STCG + 4% cess)
LTCG_EFFECTIVE_RATE = 0.125 * 1.04# 13.0% (12.5% LTCG + 4% cess)


def apply_indian_post_tax(gross_return_pct: float, hold_days: int) -> float:
    """Apply slippage & Indian equity capital gains tax (with 4% cess) to a trade return."""
    net = gross_return_pct - (ROUND_TRIP_COST_PCT * 100.0)
    if net > 0:
        tax_rate = LTCG_EFFECTIVE_RATE if hold_days >= 365 else STCG_EFFECTIVE_RATE
        net *= (1.0 - tax_rate)
    return round(net, 2)


def compute_max_drawdown(equity_series: list[float]) -> float:
    """Return max peak-to-trough drawdown as a positive percentage."""
    if not equity_series:
        return 0.0
    peak = equity_series[0]
    max_dd = 0.0
    for val in equity_series:
        if val > peak:
            peak = val
        if peak > 0:
            dd = (peak - val) / peak * 100.0
            if dd > max_dd:
                max_dd = dd
    return round(max_dd, 2)


def compute_cagr(start_equity: float, end_equity: float, days: int) -> float:
    """Annualized CAGR (%) from equity ratio over `days`."""
    if start_equity <= 0 or end_equity <= 0 or days < 7:
        return 0.0
    years = days / 365.25
    return round(((end_equity / start_equity) ** (1.0 / years) - 1.0) * 100.0, 2)


def evaluate_readiness(state_path: str = "state/shadow_state.json") -> dict:
    """Load persisted shadow state (if present) and evaluate live-deployment gate."""
    base_state = {
        "start_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "base_capital": 100000.0,
        "equity_curve": [100000.0],
        "closed_trades": 0,
        "post_tax_equity": 100000.0,
    }
    if os.path.exists(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            base_state.update(loaded)
        except Exception:
            pass

    try:
        start_dt = datetime.strptime(base_state["start_date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        days_tracked = max(0, (datetime.now(timezone.utc) - start_dt).days)
    except Exception:
        days_tracked = 0

    post_tax_cagr = compute_cagr(
        float(base_state["base_capital"]),
        float(base_state["post_tax_equity"]),
        days_tracked,
    )
    max_dd = compute_max_drawdown([float(x) for x in base_state.get("equity_curve", [100000.0])])
    closed_trades = int(base_state.get("closed_trades", 0))

    ready = (
        days_tracked >= MIN_TRACKING_DAYS
        and closed_trades >= MIN_CLOSED_TRADES
        and post_tax_cagr >= TARGET_POST_TAX_CAGR
        and max_dd < MAX_ALLOWED_DD
    )

    return {
        "status": "READY_FOR_LIVE_DEPLOY" if ready else "PAPER_SHADOW_AUTO",
        "ready_for_live": ready,
        "days_tracked": days_tracked,
        "min_days_required": MIN_TRACKING_DAYS,
        "closed_trades": closed_trades,
        "min_trades_required": MIN_CLOSED_TRADES,
        "post_tax_cagr_pct": post_tax_cagr,
        "target_cagr_pct": TARGET_POST_TAX_CAGR,
        "max_drawdown_pct": max_dd,
        "max_allowed_dd_pct": MAX_ALLOWED_DD,
    }
