import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import monitor_v3
from monitor_v3 import differences, fund_snapshot, historical_holdings, stock_market, update
from research import concentration_test, study


class MonitorTests(unittest.TestCase):
    def test_units_and_holdings_attribution(self):
        yesterday = {"1": {"code": "1", "shares": 100, "weight": 12},
                     "2": {"code": "2", "shares": 10, "weight": 5}}
        today = {"1": {"code": "1", "shares": 160, "weight": 12}}
        keep, exit_ = list(differences(today, yesterday, 150, 100))
        self.assertEqual((keep["shares_delta"], keep["flow_shares"], keep["rebalance_shares"]), (60, 50, 10))
        self.assertEqual((exit_["shares"], exit_["shares_delta"], exit_["weight"]), (0, -10, None))
        self.assertIsNone(next(differences(today, yesterday, None, 100))["rebalance_shares"])

    def test_rejects_partial_fund_snapshot(self):
        with self.assertRaisesRegex(ValueError, "不完整"):
            fund_snapshot({"profile": {"etf_code": "00406A", "latest_date": "20261207"},
                           "summary": {"as_of_date": "20261207", "position_count": 56},
                           "positions": []})

    def test_history_reverses_exit_and_drops_unverified_weights(self):
        previous, latest = "20261204", "20261207"
        current = {"1": {"code": "1", "shares": 12, "weight": 2}}
        doc = {"events": {"total": 1}, "series": [{"trade_date": latest, "position_count": 1},
                {"trade_date": previous, "position_count": 2}]}
        event = {"etf": "00406A", "event_id": "exit", "trade_date": latest, "stock_code": "2",
                 "stock_name": "股票", "shares_after": 0, "shares_before": 20}
        rows, err = historical_holdings(latest, current, doc, lambda _: {"offset": 0, "total": 1, "rows": [event]})
        self.assertIsNone(err)
        self.assertEqual(rows[previous]["2"]["shares"], 20)
        self.assertIsNone(rows[previous]["1"]["weight"])

    def test_same_day_market_join_and_twenty_session_volume_baseline(self):
        dates = [f"202611{i:02}" for i in range(1, 22)]
        quotes = {d: {"1": {"volume": 10, "amount": 100, "close": 10}} for d in dates}
        d = dates[-1]
        quotes[d]["1"]["volume"] = 25
        cache = {"listed_quotes": quotes, "listed_institutions": {d: {"1": {"total": 2}}}}
        market = stock_market(dates, {d: {"1": {}}}, cache)[d]
        self.assertEqual(market["proxy"], .2)
        self.assertEqual(market["rows"]["1"]["volume_ratio"], 2.5)
        incomplete = stock_market(dates, {d: {"1": {}, "2": {}}}, cache)[d]
        self.assertEqual(incomplete["matched"], 1)
        self.assertIsNone(incomplete["proxy"])

    def test_backtest_uses_trading_sessions_and_excludes_unmatured_returns(self):
        a, b, c, d = "20261203", "20261204", "20261207", "20261208"
        result = study({a: 100, b: 110, c: 99, d: 121}, {a: {"sc_lots": 5}, b: {"sc_lots": 6}},
                       {b}, {}, {}, {}, {})
        groups = {(r["group"], r["horizon"]): r for r in result["backtests"]}
        self.assertAlmostEqual(groups["SC 增加", 1]["mean"], -10)
        self.assertEqual(groups["SC 增加", 3]["n"], 0)
        self.assertAlmostEqual(groups["到期前一交易日", 3]["mean"], 21)
        self.assertAlmostEqual(groups["到期後一交易日", 1]["mean"], (121/99-1)*100)
        self.assertEqual(groups["SC 增加", 20]["n"], 0)

    def test_fisher_known_fixed_margins(self):
        event = {"settlement": True, "near_settlement": True, "breadth": .8}
        control = {"settlement": False, "near_settlement": False, "breadth": .1}
        result = concentration_test([event]*5 + [control]*5)
        self.assertEqual((result["event_hits"], result["control_n"]), (5, 5))
        self.assertAlmostEqual(result["p"], 2/252)
        self.assertIsNone(concentration_test([event]*4 + [control]*5)["p"])

    def test_failed_fetch_preserves_snapshots_and_reports_actual_date(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            monitor_v3.write(root/"v3-cache.json", {"holdings": {"20261207": {
                "1": {"code": "1", "shares": 2}}}})
            with patch.object(monitor_v3, "ROOT", root), patch.object(monitor_v3, "request", side_effect=OSError("離線")):
                update()
            payload = monitor_v3.load(root/"v3.json")
            self.assertEqual(payload["date"], "20261207")
            self.assertFalse(payload["status"]["fund"]["ok"])
            self.assertEqual(payload["status"]["fund"]["date"], "20261207")
            self.assertEqual(payload["stocks"][0]["shares"], 2)


if __name__ == "__main__":
    unittest.main()
