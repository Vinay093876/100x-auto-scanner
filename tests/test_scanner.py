import unittest

import intel_engine as ie
import readiness_tracker as rt
import scanner
import screener_fallback as sf


class TestQuantScannerV52(unittest.TestCase):
    def test_universe_and_guardrails(self):
        self.assertEqual(scanner.SCAN_LIMIT, 750)
        self.assertEqual(scanner.DEEP_SCAN_LIMIT, 35)
        self.assertEqual(scanner.MIN_ADTV_CR, 10.0)
        self.assertEqual(scanner.BENCHMARK_SYMBOL, "HDFCSML250.NS")
        self.assertIn("ind_niftytotalmarket_list.csv", scanner.NSE_LIST_URLS[0][1])

    def test_ticker_helpers(self):
        self.assertEqual(scanner._safe_ticker("ULTRACEMCO"), "ULTRACEMCO.NS")
        self.assertEqual(scanner._safe_ticker("DATAPATTNS"), "DATAPATTNS.NS")
        self.assertEqual(scanner._safe_ticker("^CNXIT"), "^CNXIT")
        self.assertEqual(scanner._normalize_key("HDFCSML250.NS"), "HDFCSML250")
        self.assertEqual(scanner._normalize_key("^CNXPHARMA"), "^CNXPHARMA")

    def test_scorecard_classifiers(self):
        self.assertEqual(scanner.classify_opm(0.18), "High")
        self.assertEqual(scanner.classify_opm(0.12), "Mid")
        self.assertEqual(scanner.classify_opm(0.05), "Low")
        self.assertEqual(scanner.classify_cfo_debt(100, 0.2), "Strong")
        self.assertEqual(scanner.classify_cfo_debt(100, 0.8), "Avg")
        self.assertEqual(scanner.classify_cfo_debt(-10, 0.8), "Weak")
        self.assertEqual(scanner.classify_rs_label(0.10), "Beat")
        self.assertEqual(scanner.classify_rs_label(0.00), "Inline")
        self.assertEqual(scanner.classify_rs_label(-0.10), "Lag")

    def test_post_tax_readiness_gate(self):
        self.assertLess(rt.apply_indian_post_tax(10.0, 120), 8.0)
        self.assertGreater(rt.apply_indian_post_tax(10.0, 400), 8.0)
        self.assertEqual(rt.compute_max_drawdown([100, 120, 96, 110]), 20.0)
        self.assertGreaterEqual(rt.compute_cagr(100000, 130000, 365), 29.9)
        gate = rt.evaluate_readiness("state/does_not_exist.json")
        self.assertEqual(gate["status"], "PAPER_SHADOW_AUTO")
        self.assertFalse(gate["ready_for_live"])

    def test_mega_themes_and_screener_parser(self):
        for theme in (
            "AI & Data Centers",
            "Semiconductors & EMS",
            "Automation & Robotics",
            "Electricity & Grid",
            "CDMO & Pharma",
            "New-Age Tech & Startups",
        ):
            self.assertIn(theme, ie.GOVT_THEMES)
        html = (
            '<ul id="top-ratios"><li><span class="name">ROCE</span>'
            '<span class="number">24.5</span></li>'
            '<li><span class="name">Stock P/E</span>'
            '<span class="number">42.1</span></li></ul>'
        )
        self.assertEqual(sf._extract_ratio(html, "ROCE"), 24.5)
        self.assertEqual(sf._extract_ratio(html, "Stock P/E"), 42.1)


if __name__ == "__main__":
    unittest.main()
