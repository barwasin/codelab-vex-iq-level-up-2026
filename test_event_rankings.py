import importlib.util
from pathlib import Path
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("updater", Path(__file__).resolve().parent / "update_event_rankings.py")
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def feed(key="ES A"):
    cfg = updater.identity(key)
    teams = list(updater.EVENTS[key][5]) + [f"{90000 + i}A" for i in range(12)]
    rows = [
        {"event": {"id": cfg["eventId"], "code": cfg["sku"]},
         "division": {"id": cfg["divisionId"], "name": "Division " + cfg["division"]},
         "team": {"name": team}, "rank": i + 1,
         "average_points": 150.67, "high_score": 192, "total_points": 452}
        for i, team in enumerate(teams)
    ]
    return {"meta": {"current_page": 1, "last_page": 1, "next_page_url": None,
                     "total": len(rows), "from": 1, "to": len(rows)}, "data": rows}


class RankingValidationTests(unittest.TestCase):
    def test_preserves_official_ranks_and_scores(self):
        rows = updater.validate_feed(feed(), "ES A")
        self.assertEqual(rows["2999C"], {"rank": 2, "average": 150.67, "high": 192, "total": 452})

    def test_rejects_incomplete_page(self):
        data = feed()
        data["meta"]["total"] += 1
        with self.assertRaises(ValueError):
            updater.validate_feed(data, "ES A")

    def test_rejects_other_event_and_division(self):
        for mutation in (lambda d: d["data"][0]["event"].update(id=64433),
                         lambda d: d["data"][0]["division"].update(id=2)):
            with self.subTest(mutation=mutation):
                data = feed()
                mutation(data)
                with self.assertRaises(ValueError):
                    updater.validate_feed(data, "ES A")

    def test_rejects_duplicate_teams(self):
        data = feed()
        data["data"][-1]["team"] = data["data"][0]["team"]
        with self.assertRaises(ValueError):
            updater.validate_feed(data, "ES A")

    def test_allows_source_supplied_tied_ranks(self):
        data = feed()
        data["data"][1]["rank"] = 1
        self.assertEqual(updater.validate_feed(data, "ES A")["2999C"]["rank"], 1)

    def test_rejects_missing_tracked_team(self):
        data = feed()
        data["data"][0]["team"]["name"] = "80000X"
        with self.assertRaises(ValueError):
            updater.validate_feed(data, "ES A")

    def test_rejects_invalid_scores(self):
        for field, value in [("average_points", float("nan")), ("high_score", -1),
                             ("high_score", True), ("rank", 1.5), ("total_points", 100)]:
            with self.subTest(field=field, value=value):
                data = feed()
                data["data"][0][field] = value
                with self.assertRaises(ValueError):
                    updater.validate_feed(data, "ES A")


class RefreshTests(unittest.TestCase):
    def test_four_divisions_and_per_division_freshness(self):
        result, failures = updater.refresh({}, lambda opener, key: feed(key), lambda: "2026-12-18T13:00:00Z")
        self.assertEqual(failures, 0)
        self.assertEqual(set(result["events"]), set(updater.EVENTS))
        for key, entry in result["events"].items():
            self.assertEqual(entry["status"], "ok")
            self.assertEqual(entry["fetchedAt"], "2026-12-18T13:00:00Z")
            self.assertEqual(entry["eventId"], updater.EVENTS[key][0])

    def test_network_error_retains_last_success(self):
        previous, _ = updater.refresh({}, lambda opener, key: feed(key), lambda: "2026-12-18T13:00:00Z")
        def failed_fetch(opener, key):
            raise OSError("Unavailable")
        result, failures = updater.refresh(previous, failed_fetch, lambda: "2026-12-18T13:05:00Z")
        self.assertEqual(failures, 4)
        for key, entry in result["events"].items():
            self.assertEqual(entry["fetchedAt"], "2026-12-18T13:00:00Z")
            self.assertEqual(entry["lastAttemptAt"], "2026-12-18T13:05:00Z")
            self.assertEqual(entry["rankings"], previous["events"][key]["rankings"])
            self.assertEqual(entry["status"], "error")

    def test_first_failure_is_unavailable_not_zero(self):
        result, _ = updater.refresh({}, lambda opener, key: {}, lambda: "2026-12-18T13:00:00Z")
        self.assertIsNone(result["events"]["ES A"]["fetchedAt"])
        self.assertEqual(result["events"]["ES A"]["rankings"], {})

    def test_partial_failure_does_not_stale_other_divisions(self):
        def mixed_fetch(opener, key):
            if key == "ES A":
                raise ValueError("Invalid response")
            return feed(key)
        result, failures = updater.refresh({}, mixed_fetch)
        self.assertEqual(failures, 1)
        self.assertEqual(result["events"]["ES A"]["status"], "error")
        self.assertEqual(result["events"]["MS B"]["status"], "ok")

    def test_decreasing_data_is_rejected(self):
        previous, _ = updater.refresh({}, lambda opener, key: feed(key))
        def shortened(opener, key):
            data = feed(key)
            data["data"].pop()
            data["meta"]["total"] -= 1
            data["meta"]["to"] -= 1
            return data
        result, failures = updater.refresh(previous, shortened)
        self.assertEqual(failures, 4)
        self.assertEqual(result["events"]["ES A"]["rankings"], previous["events"]["ES A"]["rankings"])

    def test_rate_limit_stops_batch_and_preserves_unattempted_times(self):
        previous, _ = updater.refresh({}, lambda opener, key: feed(key), lambda: "2026-12-18T13:00:00Z")
        calls = []
        def limited(opener, key):
            calls.append(key)
            raise HTTPError("https://events.vex.com", 429, "Too Many Requests", {"Retry-After": "900"}, None)
        result, failures = updater.refresh(previous, limited, lambda: "2026-12-18T13:05:00Z")
        self.assertEqual(calls, ["ES A"])
        self.assertEqual(failures, 4)
        self.assertEqual(result["retryAt"], "2026-12-18T13:20:00Z")
        self.assertEqual(result["events"]["ES B"]["lastAttemptAt"], "2026-12-18T13:00:00Z")
        self.assertEqual(result["events"]["ES A"]["fetchedAt"], "2026-12-18T13:00:00Z")
        self.assertEqual(result["events"]["MS A"]["rankings"], previous["events"]["MS A"]["rankings"])

    def test_cooldown_makes_no_requests_or_timestamp_changes(self):
        previous, _ = updater.refresh({}, lambda opener, key: feed(key), lambda: "2026-12-18T13:00:00Z")
        previous["retryAt"] = "2026-12-18T14:00:00Z"
        def forbidden(opener, key):
            self.fail("No source request is permitted during cooldown")
        result, failures = updater.refresh(previous, forbidden, lambda: "2026-12-18T13:10:00Z")
        self.assertEqual(result, previous)
        self.assertEqual(failures, 0)

    def test_expired_cooldown_can_refresh_and_is_cleared(self):
        previous = {"retryAt": "2026-12-18T13:00:00Z"}
        result, failures = updater.refresh(previous, lambda opener, key: feed(key), lambda: "2026-12-18T13:05:00Z")
        self.assertEqual(failures, 0)
        self.assertIsNone(result["retryAt"])

    def test_retry_after_http_date_or_missing_header(self):
        self.assertEqual(updater.retry_at("Fri, 18 Dec 2026 15:00:00 GMT", "2026-12-18T13:00:00Z"), "2026-12-18T15:00:00Z")
        self.assertEqual(updater.retry_at(None, "2026-12-18T13:00:00Z"), "2026-12-18T13:05:00Z")

    def test_bootstraps_only_once_per_public_event(self):
        class Response:
            status = 200
            def __init__(self, url):
                self.url = url
                self.headers = {"Content-Type": "application/json"}
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def geturl(self): return self.url
            def read(self, limit):
                return b'{}' if "/api/" in self.url else b'RE-VIQRC-26-4432 RE-VIQRC-26-4433'
        class Opener:
            bootstrapped_events = set()
            urls = []
            def open(self, request, timeout):
                self.urls.append(request.full_url)
                return Response(request.full_url)
        opener = Opener()
        for key in updater.EVENTS:
            updater.fetch_division(opener, key)
        self.assertEqual(len(opener.urls), 6)
        self.assertEqual(sum("/api/" not in url for url in opener.urls), 2)


if __name__ == "__main__":
    unittest.main()
