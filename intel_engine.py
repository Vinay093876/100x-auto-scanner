#!/usr/bin/env python3
"""
Macro, Government-Interest & News Intelligence Engine (Free Google News RSS)
----------------------------------------------------------------------------
- Tracks India Government Capex / Policy Themes (PLI, Defence, Railways, Renewables,
  Semiconductors/EMS, Power/Grid, Data Centers, Pharma/API, Water/Infra).
- Tracks broad FII / DII flow sentiment headlines.
- Scans individual candidate stocks for:
    * Positive catalysts (order win, contract, expansion, PLI, capex, FII/DII buying)
    * Red flags / Kill-Switch news (auditor resign, SEBI notice, ED raid, fraud, default, pledge invoked)
Never fabricates data: if RSS fetch fails, returns neutral/empty tags cleanly.
"""
from __future__ import annotations

import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import requests

GNEWS_RSS_BASE = "https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"

GOVT_THEMES = {
    "AI & Data Centers": ["India AI data center investment", "GPU cloud AI India"],
    "Semiconductors & EMS": ["India semiconductor PLI", "electronics manufacturing EMS India"],
    "Automation & Robotics": ["industrial automation India", "robotics factory automation India"],
    "Electricity & Grid": ["India electricity power transmission capex", "smart meter grid India"],
    "CDMO & Pharma": ["India CDMO contract pharma", "API pharma PLI India"],
    "Defence": ["India defence order", "MoD contract Make in India"],
    "Railways": ["Indian Railways capex order", "Vande Bharat contract"],
    "Renewables & Solar": ["India solar PLI", "green hydrogen India capex"],
    "Water & Infra": ["Jal Jeevan Mission order", "India infrastructure capex"],
    "New-Age Tech & Startups": ["India startup IPO Zomato Paytm Meesho Urban Company", "consumer tech profitability India"],
}

CATALYST_KEYWORDS = (
    "order win", "wins order", "contract", "bagged", "loi", "letter of award",
    "expansion", "capex", "pli", "commission", "joint venture", "acquisition",
    "breakout", "record revenue", "strong quarter", "fii", "dii", "stake buy",
    "export order", "defence order", "railway order", "solar project",
)

RED_FLAG_KEYWORDS = (
    "auditor resign", "auditor quits", "qualified opinion", "adverse remark",
    "sebi notice", "sebi ban", "sebi order", "ed raid", "income tax raid",
    "fraud", "insolvency", "nclt", "default", "pledge invoked", "promoter exit",
    "forensic audit", "whistleblower", "arrest", "penalty", "show cause",
)

ORDER_BOOK_KEYWORDS = (
    "order book", "orderbook", "order win", "bagged order", "awarded contract",
    "multi-year contract", "crore order", "l1 bidder", "tender win",
)


def _fetch_rss_titles(query: str, limit: int = 12, timeout: int = 5) -> list[str]:
    """Fetch recent headline titles from Google News RSS (free, no API key)."""
    url = GNEWS_RSS_BASE.format(query=urllib.parse.quote(query))
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200 or not r.text.strip():
            return []
        root = ET.fromstring(r.text)
        titles: list[str] = []
        for item in root.findall(".//item")[:limit]:
            title_el = item.find("title")
            if title_el is not None and title_el.text:
                titles.append(title_el.text.strip())
        return titles
    except Exception:
        return []


def scan_govt_themes() -> list[dict]:
    """Rank Indian government-capex / policy themes by recent news velocity."""
    results = []
    for theme, queries in GOVT_THEMES.items():
        titles = _fetch_rss_titles(f"{queries[0]} when:14d", limit=15)
        score = min(100, len(titles) * 7)
        results.append({
            "theme": theme,
            "headline_count": len(titles),
            "theme_score": score,
            "sample_headline": titles[0][:120] if titles else "",
        })
    results.sort(key=lambda x: x["theme_score"], reverse=True)
    return results


def scan_macro_flows() -> dict:
    """Summarize recent FII / DII institutional flow headline sentiment."""
    titles = _fetch_rss_titles("FII DII flows India stock market when:7d", limit=10)
    joined = " ".join(titles).lower()
    bull_hits = sum(1 for kw in ("inflow", "buyers", "buying", "net buy", "bullish", "record") if kw in joined)
    bear_hits = sum(1 for kw in ("outflow", "sellers", "selling", "net sell", "bearish", "exit") if kw in joined)
    if not titles:
        sentiment = "Neutral / Unavailable"
    elif bull_hits > bear_hits + 1:
        sentiment = "Risk-On (Inflows)"
    elif bear_hits > bull_hits + 1:
        sentiment = "Risk-Off (Outflows)"
    else:
        sentiment = "Mixed / Selective"
    return {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "sentiment": sentiment,
        "bull_hits": bull_hits,
        "bear_hits": bear_hits,
        "headline_count": len(titles),
        "top_headline": titles[0][:140] if titles else "",
    }


def scan_stock_news(ticker: str, company_name: str = "") -> dict:
    """
    Analyze recent (30-day) news for a candidate stock.
    Returns catalyst score, order-book headline signal, and red-flag kill-switch alert.
    """
    label = company_name if company_name and len(company_name) >= 4 else ticker
    query = f'"{label}" NSE stock when:30d'
    titles = _fetch_rss_titles(query, limit=12)

    catalyst_hits = 0
    order_hits = 0
    red_flags: list[str] = []

    for title in titles:
        tl = title.lower()
        for kw in CATALYST_KEYWORDS:
            if kw in tl:
                catalyst_hits += 1
                break
        for kw in ORDER_BOOK_KEYWORDS:
            if kw in tl:
                order_hits += 1
                break
        for kw in RED_FLAG_KEYWORDS:
            if kw in tl:
                red_flags.append(title[:120])
                break

    news_score = max(0, min(100, 50 + catalyst_hits * 8 - len(red_flags) * 35))
    return {
        "news_score": news_score,
        "catalyst_hits": catalyst_hits,
        "order_win_signal": order_hits > 0,
        "red_flag_count": len(red_flags),
        "red_flag_headline": red_flags[0] if red_flags else "",
        "headline_count": len(titles),
        "top_headline": titles[0][:120] if titles else "",
    }
