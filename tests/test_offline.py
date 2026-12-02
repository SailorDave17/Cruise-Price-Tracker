"""Offline tests: no request ever leaves the machine.

    python -m unittest discover -s tests
"""
import unittest
from unittest import mock

from tracker import royal_api
from tracker.diff import NotComparable, diff_snapshots
from tracker.snapshot import build_snapshot, extract_price


def raw(pid, price=None, unit="Per Day", title=None):
    p = None
    if price is not None:
        p = [{"currency": "USD", "promotionalPrice": None, "shipboardPrice": None,
              "formattedPromotionalPrice": None, "formattedBasePrice": f"${price}",
              "salesUnit": {"code": "x", "name": unit, "label": unit}}]
    return {"id": pid, "title": title or pid, "price": p}


def snap(tagged, warnings=()):
    return build_snapshot(ship_code="ST", sail_date="20270221", currency="USD",
                          categories={}, tagged_products=tagged, request_count=0,
                          warnings=list(warnings))


class ExtractPrice(unittest.TestCase):
    def test_precedence_promo_over_base(self):
        self.assertEqual(extract_price({"formattedPromotionalPrice": "$73.99",
                                        "formattedBasePrice": "$115.00"}), 73.99)

    def test_zero_and_missing_are_none(self):
        self.assertIsNone(extract_price({"formattedBasePrice": "$0.00"}))
        self.assertIsNone(extract_price(None))

    def test_thousands_separator(self):
        self.assertEqual(extract_price({"formattedBasePrice": "$2,294.00"}), 2294.0)


class BuildSnapshot(unittest.TestCase):
    def test_one_id_in_many_categories_is_one_product(self):
        s = snap([("beverage", None, raw("Y8ZH", 713.93)),
                  ("internet", None, raw("Y8ZH", 713.93))])
        self.assertEqual(list(s["products"]), ["Y8ZH"])
        self.assertEqual(s["products"]["Y8ZH"]["categories"], ["beverage", "internet"])

    def test_priced_copy_beats_null_copy_in_either_order(self):
        for order in ([("cococay", None, raw("ZH01")), ("shorex", 2, raw("ZH01", 138.99))],
                      [("shorex", 2, raw("ZH01", 138.99)), ("cococay", None, raw("ZH01"))]):
            s = snap(order)
            self.assertEqual(s["products"]["ZH01"]["price"], 138.99)
            self.assertEqual(s["products"]["ZH01"]["days"], [2])
            self.assertEqual(s["price_conflicts"], [])

    def test_two_different_prices_is_a_conflict_not_a_warning(self):
        s = snap([("a", None, raw("P", 10)), ("b", None, raw("P", 12))])
        self.assertEqual(len(s["price_conflicts"]), 1)
        self.assertTrue(s["complete"])

    def test_warning_makes_snapshot_incomplete(self):
        self.assertFalse(snap([], warnings=["category 'spa' returned 0"])["complete"])


class Diff(unittest.TestCase):
    def test_classifies_every_kind_of_change(self):
        old = snap([("c", None, raw("drop", 100)), ("c", None, raw("rise", 50)),
                    ("c", None, raw("same", 5)), ("c", None, raw("gone", 9)),
                    ("c", None, raw("lost", 20)), ("c", None, raw("found"))])
        new = snap([("c", None, raw("drop", 80)), ("c", None, raw("rise", 55)),
                    ("c", None, raw("same", 5)), ("c", None, raw("lost")),
                    ("c", None, raw("found", 30)), ("c", None, raw("new", 7))])
        d = diff_snapshots(old, new)
        self.assertEqual([(r["id"], r["delta"], r["pct"]) for r in d["price_drops"]],
                         [("drop", -20.0, -20.0)])
        self.assertEqual([r["id"] for r in d["price_rises"]], ["rise"])
        self.assertEqual([r["id"] for r in d["now_unpriced"]], ["lost"])
        self.assertEqual([r["id"] for r in d["newly_priced"]], ["found"])
        self.assertEqual([r["id"] for r in d["added"]], ["new"])
        self.assertEqual([r["id"] for r in d["removed"]], ["gone"])

    def test_losing_a_price_is_never_a_price_change(self):
        d = diff_snapshots(snap([("c", None, raw("p", 20))]), snap([("c", None, raw("p"))]))
        self.assertEqual(d["price_drops"] + d["price_rises"], [])

    def test_removed_suppressed_when_new_snapshot_incomplete(self):
        d = diff_snapshots(snap([("c", None, raw("gone", 9))]), snap([], warnings=["partial"]))
        self.assertEqual(d["removed"], [])
        self.assertEqual(d["removed_suppressed"], 1)

    def test_different_sailings_refused(self):
        other = snap([])
        other["sail_date"] = "2027-02-28"
        with self.assertRaises(NotComparable):
            diff_snapshots(snap([]), other)


class FakeResponse:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self._body = body
        self.text = text if text is not None else str(body)
        self.content = self.text.encode()

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


def page_of(n):
    return {"data": {"products": {"commerceProducts": [{"id": str(i)} for i in range(n)]}}}


class FetchLayer(unittest.TestCase):
    def api(self, responses):
        a = royal_api.RoyalApi(appkey="test", delay_s=1.0)
        a._session = mock.Mock()
        a._session.request.side_effect = responses
        return a

    def setUp(self):
        patcher = mock.patch.object(royal_api.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def test_short_page_ends_paging_without_terminator_request(self):
        a = self.api([FakeResponse(body=page_of(12)), FakeResponse(body=page_of(5))])
        self.assertEqual(len(a.get_products("ST", "20270221", "spa")), 17)
        self.assertEqual(a.stats.requests, 2)

    def test_4xx_is_blocked_and_not_retried(self):
        # JSON bodies on purpose: an HTML body would be caught by the
        # non-JSON branch and this test would pass without the status check.
        for status in (403, 429):
            a = self.api([FakeResponse(status, body={"message": "denied"})])
            with self.assertRaises(royal_api.Blocked):
                a.get_categories("ST", "20270221")
            self.assertEqual(a.stats.requests, 1)

    def test_html_wall_with_200_is_blocked(self):
        a = self.api([FakeResponse(200, body=None, text="<html>captcha</html>")])
        with self.assertRaises(royal_api.Blocked):
            a.get_categories("ST", "20270221")

    def test_5xx_retried_once_then_fails(self):
        a = self.api([FakeResponse(503, text="x"), FakeResponse(503, text="x")])
        with self.assertRaises(royal_api.FetchError):
            a.get_categories("ST", "20270221")
        self.assertEqual(a.stats.requests, 2)

    def test_delay_happens_before_every_request(self):
        a = self.api([FakeResponse(body=page_of(3))])
        a.get_products("ST", "20270221", "spa")
        self.sleep.assert_called_with(1.0)

    def test_delay_floor(self):
        with self.assertRaises(ValueError):
            royal_api.RoyalApi(appkey="test", delay_s=0.2)


class Watch(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.out = Path(tempfile.mkdtemp())

    def test_block_writes_stop_file_and_next_run_sends_nothing(self):
        from tracker.watch import run
        calls = []

        def blocked(ship, d):
            calls.append(d)
            raise royal_api.Blocked("HTTP 403")

        self.assertEqual(run("ST", "2027-02-21", self.out, blocked), 3)
        self.assertTrue((self.out / "BLOCKED").exists())
        self.assertEqual(run("ST", "2027-02-21", self.out, blocked), 3)
        self.assertEqual(len(calls), 1)

    def test_second_run_diffs_against_the_first(self):
        import json
        from tracker.watch import run
        first, second = snap([("c", None, raw("p", 20))]), snap([("c", None, raw("p", 15))])
        first["fetched_at"], second["fetched_at"] = "2026-12-02T09:15:00Z", "2026-12-03T09:15:00Z"
        for s in (first, second):
            self.assertEqual(run("ST", "2027-02-21", self.out, lambda *_, s=s: s), 0)
        rows = [json.loads(l) for l in (self.out / "watch-log.jsonl").read_text().splitlines()]
        self.assertNotIn("price_drops", rows[0])
        self.assertEqual(rows[1]["price_drops"], ["p"])

    def test_same_second_runs_still_diff_against_the_earlier_pull(self):
        import json
        from tracker.watch import run
        first, second = snap([("c", None, raw("p", 20))]), snap([("c", None, raw("p", 15))])
        first["fetched_at"] = second["fetched_at"] = "2026-12-02T09:15:00Z"
        for s in (first, second):
            run("ST", "2027-02-21", self.out, lambda *_, s=s: s)
        rows = [json.loads(l) for l in (self.out / "watch-log.jsonl").read_text().splitlines()]
        self.assertEqual(rows[1]["price_drops"], ["p"])


if __name__ == "__main__":
    unittest.main()
