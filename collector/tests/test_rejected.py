"""data/rejected.json: lots rejected as NotArt are remembered and cost no request on later nights."""
import json
import os
import tempfile
import unittest
from unittest import mock

from collector import run, validate
from collector.sources.base import Adapter
from collector.tests.fakes import FakeFetcher
from collector.tests.test_validate import HOUSE

SALE = {"id": "s1", "title": "Fine Art", "date": "2099-01-05", "end_date": "2099-01-06", "url": "https://x.test/s1"}
URL = "https://x.test/lot/{}"
PAGES = {
    URL.format(1): "oil",         # an art lot
    URL.format(2): "table",       # NotArt
    URL.format(3): "bad",         # fails validation (ValueError): must be retried, not remembered
    URL.format(4): "blank",       # the reader finds nothing (changed page): NotArt from the headline alone, not remembered
}


class FakeAdapter(Adapter):
    def list_sales(self, house):
        return [SALE]

    def list_lots(self, house, sale):
        refs = [{"id": str(n), "url": URL.format(n), "lot_number": str(n), "title": "t"} for n in (1, 2, 3, 4)]
        return self.fetch_lots(house, refs, lambda lot: None, self.parse_lot)

    @staticmethod
    def parse_lot(html, url, house):
        if html == "blank":
            return {"lot_url": url}
        if html == "table":
            return {"lot_url": url, "title": "Victorian silver ring", "medium_detail": "silver"}
        return {"lot_url": url, "title": "Harbour", "artist_text": "John Piper (1903-1992)", "medium_detail": "oil on canvas"}


class RejectedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.houses = os.path.join(self.tmp.name, "houses.json")
        self.out = os.path.join(self.tmp.name, "lots.json")
        self.rejected = os.path.join(self.tmp.name, "rejected.json")
        with open(self.houses, "w") as f:
            json.dump({"houses": [dict(HOUSE, adapter="fake", enabled=True, crawl_delay=3)]}, f)

    def go(self, *extra, bad=URL.format(3)):
        """One run with a fresh FakeFetcher; returns the URLs it fetched."""
        fetcher = FakeFetcher(PAGES)
        fetcher.close = lambda: None
        real = validate.validate_lot
        check = lambda lot: ["bad"] if lot["lot_url"] == bad else real(lot)  # noqa: E731
        with mock.patch.object(run, "get_adapter", return_value=FakeAdapter), \
                mock.patch.object(run, "Fetcher", return_value=fetcher), \
                mock.patch.object(validate, "validate_lot", check), \
                mock.patch.object(run, "uk_today", return_value="2098-12-01"), \
                self.assertLogs("collector", level="INFO"):
            run.main(["--houses", self.houses, "--out", self.out, *extra])
        return fetcher.calls

    def stored(self):
        with open(self.rejected) as f:
            return json.load(f)

    def test_a_not_art_lot_is_not_fetched_again_and_a_value_error_is_retried(self):
        first = self.go()
        self.assertEqual(sorted(first), sorted(URL.format(n) for n in (1, 2, 3, 4)))
        entries = self.stored()["lots"]
        self.assertEqual([(e["url"], e["house_id"], e["last_day"]) for e in entries],
                         [(URL.format(2), HOUSE["id"], "2099-01-06")])  # only NotArt; ids, URLs, dates only
        self.assertEqual(set(entries[0]), {"id", "house_id", "url", "last_day"})
        second = self.go()
        self.assertNotIn(URL.format(2), second)
        self.assertIn(URL.format(3), second)
        self.assertIn(URL.format(4), second)  # a page the reader could not read is never remembered

    def test_an_expired_entry_is_dropped(self):
        with open(self.rejected, "w") as f:
            json.dump({"lots": [{"id": "a", "house_id": HOUSE["id"], "url": "https://x.test/old", "last_day": "2098-11-30"},
                                {"id": "b", "house_id": HOUSE["id"], "url": "https://x.test/new", "last_day": "2098-12-01"}]}, f)
        self.go()
        self.assertEqual({e["url"] for e in self.stored()["lots"]}, {"https://x.test/new", URL.format(2)})

    def test_diagnose_writes_no_rejected_file(self):
        self.go("--diagnose", "--diagnose-dir", os.path.join(self.tmp.name, "diag"))
        self.assertFalse(os.path.exists(self.rejected))
        self.assertFalse(os.path.exists(self.out))


if __name__ == "__main__":
    unittest.main()
