"""Pure tests: verify background isolation and real-time snapshot semantics."""
from datetime import datetime
from threading import Event
import time
import unittest

import pandas as pd

from data.tushare_client import CHINA_TZ
from market.quotes import QuoteService, normalize_live_quotes, _patterns


class QuoteServiceTests(unittest.TestCase):
    def test_wildcard_batched(self):
        self.assertEqual(_patterns(["510300.SH", "512100.SH", "159915.SZ", "159928.SZ"]),
                         ("15*.SZ", "5*.SH"))

    def test_live_normalizes_units_and_pct(self):
        source = pd.DataFrame({"ts_code":["510300.SH"], "name":["ETF"], "close":[1.02],
                               "pre_close":[1.0], "vol":[1234], "amount":[3456],
                               "trade_time":["2026-12-25 14:55:00"]})
        quote = normalize_live_quotes(source, datetime(2026, 12, 25, 15, 0, tzinfo=CHINA_TZ)).iloc[0]
        self.assertAlmostEqual(quote["change_pct"], 2)
        self.assertEqual(quote["volume"], 1234)
        self.assertEqual(quote["amount"], 3456)
        self.assertFalse(quote["quote_date_inferred"])

    def test_nonblocking_and_coalesced(self):
        entered = Event()
        release = Event()
        calls = []

        def slow(symbols):
            calls.append(symbols)
            entered.set()
            release.wait(timeout=3)
            return pd.DataFrame({"symbol":["510300.SH"], "close":[4.1]})

        service = QuoteService(slow, ttl_seconds=20, min_interval_seconds=0)
        try:
            self.assertTrue(service.request(["510300.SH"]))
            self.assertTrue(entered.wait(1))
            self.assertTrue(service.snapshot(["510300.SH"]).pending)
            self.assertFalse(service.request(["510300.SH"], force=True))
            release.set()
            for _ in range(200):
                if not service.snapshot(["510300.SH"]).pending:
                    break
                time.sleep(.005)
            snap = service.snapshot(["510300.SH"])
            self.assertFalse(snap.pending)
            self.assertEqual(len(snap.frame), 1)
            self.assertEqual(len(calls), 1)
            self.assertFalse(service.request(["510300.SH"]))
            snap.frame.loc[0,"close"] = 99
            self.assertEqual(service.snapshot(["510300.SH"]).frame.iloc[0]["close"], 4.1)
        finally:
            release.set()
            service.close()

    def test_error_keeps_previous_cache(self):
        calls = []
        def fetch(symbols):
            calls.append(symbols)
            if len(calls) > 1:
                raise RuntimeError("provider unavailable")
            return pd.DataFrame({"symbol":["510300.SH"], "close":[4.1]})
        service = QuoteService(fetch, ttl_seconds=0, min_interval_seconds=0)
        try:
            for _ in range(2):
                self.assertTrue(service.request(["510300.SH"], force=True))
                for _ in range(200):
                    if not service.snapshot(["510300.SH"]).pending:
                        break
                    time.sleep(.005)
            snap = service.snapshot(["510300.SH"])
            self.assertIn("provider unavailable", snap.error)
            self.assertEqual(len(snap.frame), 1)
            self.assertIsNotNone(snap.updated_at)
        finally:
            service.close()


if __name__ == "__main__":
    unittest.main()
