#!/usr/bin/env python3
"""Refresh published iSTEMn Teamwork rankings using a fresh anonymous web session.

Only public VEX Events pages and their public results widget are read. This
script never accepts account credentials, access tokens, or browser cookies.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.cookiejar import CookieJar
import json
import math
from pathlib import Path
import re
import sys
import urllib.request
from urllib.error import HTTPError

EVENTS = {
    "ES A": (64432, "RE-VIQRC-26-4432", "ES", "A", 1, ("2999A", "2999C", "2999R", "3883X")),
    "ES B": (64432, "RE-VIQRC-26-4432", "ES", "B", 2, ("3883V",)),
    "MS A": (64433, "RE-VIQRC-26-4433", "MS", "A", 1, ("3883F", "3883Y")),
    "MS B": (64433, "RE-VIQRC-26-4433", "MS", "B", 2, ("3883A",)),
}
MAX_BYTES = 2_000_000
BASE = "https://events.vex.com"


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def identity(key: str) -> dict:
    event_id, sku, grade, division, division_id, _ = EVENTS[key]
    page = f"{BASE}/robot-competitions/vex-iq-competition/{sku}.html"
    return {
        "eventId": event_id, "sku": sku, "grade": grade,
        "division": division, "divisionId": division_id,
        "sourceUrl": f"{BASE}/api/v2/events/{event_id}/divisions/{division_id}/rankings?per_page=250",
        "eventUrl": f"{page}#division-{division.lower()}",
    }


def valid_number(value: object, *, whole: bool = False) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0
            and (not whole or int(value) == value))


def validate_feed(feed: object, key: str) -> dict:
    """Accept one complete official division response, retaining source ranks."""
    cfg = identity(key)
    if not isinstance(feed, dict) or not isinstance(feed.get("meta"), dict):
        raise ValueError("Missing ranking response metadata")
    data, meta = feed.get("data"), feed["meta"]
    if not isinstance(data, list) or not 10 <= len(data) <= 250:
        raise ValueError("Unexpected division ranking count")
    if (meta.get("current_page") != 1 or meta.get("last_page") != 1
            or meta.get("next_page_url") is not None
            or meta.get("total") != len(data) or meta.get("to") != len(data)
            or meta.get("from") != 1):
        raise ValueError("Incomplete or paginated division rankings")
    rows = {}
    for row in data:
        if not isinstance(row, dict):
            raise ValueError("Invalid ranking row")
        event, division, team = row.get("event"), row.get("division"), row.get("team")
        if (not isinstance(event, dict) or event.get("id") != cfg["eventId"]
                or event.get("code") != cfg["sku"]
                or not isinstance(division, dict) or division.get("id") != cfg["divisionId"]
                or division.get("name") != "Division " + cfg["division"]
                or not isinstance(team, dict)):
            raise ValueError("Wrong event or division in ranking row")
        name = team.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[1-9][0-9]{0,5}[A-Z]", name):
            raise ValueError("Invalid team number")
        if name in rows:
            raise ValueError("Duplicate team in rankings")
        rank, average, high, total = (row.get(field) for field in
                                       ("rank", "average_points", "high_score", "total_points"))
        if (not valid_number(rank, whole=True) or not 1 <= rank <= len(data)
                or not valid_number(average) or not valid_number(high, whole=True)
                or not valid_number(total, whole=True) or high > total
                or average > high + 0.01):
            raise ValueError("Invalid rank or score")
        rows[name] = {"rank": int(rank), "average": average,
                      "high": int(high), "total": int(total)}
    if min(row["rank"] for row in rows.values()) != 1:
        raise ValueError("Top of division rankings missing")
    if not all(team in rows for team in EVENTS[key][5]):
        raise ValueError("Tracked teams missing from division rankings")
    return dict(sorted(rows.items()))


def read_limited(response) -> bytes:
    result = response.read(MAX_BYTES + 1)
    if len(result) > MAX_BYTES:
        raise ValueError("Response exceeds size limit")
    return result


def anonymous_opener():
    # A new empty cookie jar on every run; no local/browser credentials are used.
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    opener.bootstrapped_events = set()
    return opener


def fetch_division(opener, key: str) -> object:
    cfg = identity(key)
    page_url = cfg["eventUrl"].split("#")[0]
    headers = {"User-Agent": "CodeLab-iSTEMn-Published-Rankings/1.0"}
    if cfg["eventId"] not in opener.bootstrapped_events:
        with opener.open(urllib.request.Request(page_url, headers=headers), timeout=30) as response:
            if response.status != 200 or response.geturl().split("#")[0] != page_url:
                raise ValueError("Public event page unavailable")
            page = read_limited(response).decode("utf-8", errors="replace")
            if cfg["sku"] not in page:
                raise ValueError("Unexpected public event page")
        opener.bootstrapped_events.add(cfg["eventId"])
    headers.update({"Accept": "application/json", "Referer": page_url,
                    "X-Requested-With": "XMLHttpRequest"})
    with opener.open(urllib.request.Request(cfg["sourceUrl"], headers=headers), timeout=30) as response:
        if response.status != 200 or not response.headers.get("Content-Type", "").startswith("application/json"):
            raise ValueError("Public ranking feed unavailable")
        return json.loads(read_limited(response))


def previous_entry(previous: dict, key: str) -> dict:
    cfg = identity(key)
    old = previous.get("events", {}).get(key, {}) if isinstance(previous, dict) else {}
    if isinstance(old, dict) and all(old.get(k) == v for k, v in cfg.items() if k != "eventUrl"):
        return copy.deepcopy(old)
    return {**cfg, "fetchedAt": None, "lastAttemptAt": None,
            "status": "error", "error": "Not yet fetched", "rankings": {}}


def parse_stamp(value: str) -> datetime:
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise ValueError("Timestamp must include timezone")
    return date.astimezone(timezone.utc)


def retry_at(header: str | None, attempted: str) -> str:
    """Honor seconds or HTTP-date; unknown/expired values wait at least one poll."""
    now = parse_stamp(attempted)
    retry = now + timedelta(seconds=300)
    if header:
        try:
            if header.strip().isdigit():
                retry = max(retry, now + timedelta(seconds=int(header.strip())))
            else:
                advertised = parsedate_to_datetime(header)
                if advertised.tzinfo is None:
                    advertised = advertised.replace(tzinfo=timezone.utc)
                retry = max(retry, advertised.astimezone(timezone.utc))
        except (ValueError, TypeError, OverflowError):
            pass
    return retry.isoformat(timespec="seconds").replace("+00:00", "Z")


def refresh(previous: dict, fetcher=fetch_division, now=stamp) -> tuple[dict, int]:
    started = now()
    cooldown = previous.get("retryAt") if isinstance(previous, dict) else None
    if cooldown:
        try:
            if parse_stamp(cooldown) > parse_stamp(started):
                print(f"Source cooldown until {cooldown}; no requests made", flush=True)
                return copy.deepcopy(previous), 0
        except (ValueError, TypeError):
            pass
    result = {"schemaVersion": 1, "events": {}, "retryAt": None}
    opener, failures = anonymous_opener(), 0
    for key in EVENTS:
        entry = previous_entry(previous, key)
        attempted = now()
        entry["lastAttemptAt"] = attempted
        try:
            rows = validate_feed(fetcher(opener, key), key)
            old_rows = entry.get("rankings", {})
            if old_rows and len(rows) < len(old_rows):
                raise ValueError("Division ranking count decreased")
            entry.update(identity(key))
            entry.update(fetchedAt=attempted, rankings=rows, status="ok", error=None)
        except Exception as error:
            failures += 1
            entry.update(status="error", error=type(error).__name__ + ": " + str(error)[:180])
            print(f"{key}: update failed ({type(error).__name__})", file=sys.stderr)
            if isinstance(error, HTTPError) and error.code == 429:
                result["retryAt"] = retry_at(error.headers.get("Retry-After"), now())
                result["events"][key] = entry
                # The limit applies to this source/session, so do not send more
                # requests for the other divisions in the same batch.
                for skipped in list(EVENTS)[list(EVENTS).index(key) + 1:]:
                    held = previous_entry(previous, skipped)
                    held.update(status="error", error="Source rate limited; not requested until " + result["retryAt"])
                    result["events"][skipped] = held
                    failures += 1
                break
        result["events"][key] = entry
    return result, failures


def save_result(output: Path, result: dict) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "event-rankings.json")
    args = parser.parse_args()
    previous = json.loads(args.output.read_text()) if args.output.exists() else {}
    result, failures = refresh(previous)
    save_result(args.output, result)
    print(f"Updated {len(EVENTS) - failures}/{len(EVENTS)} divisions: {args.output}")
    # Failures are represented in the JSON so the UI can show stale data honestly.
    return 0 if failures < len(EVENTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
