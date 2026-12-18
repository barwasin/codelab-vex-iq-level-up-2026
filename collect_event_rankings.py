#!/usr/bin/env python3
"""Bounded five-minute collector; source throttling can lengthen the interval."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

import update_event_rankings as updater

EVENT_END = "2026-12-20T16:00:00Z"


class PublicationConflict(RuntimeError):
    """A human edit must be preserved rather than automatically overwritten."""


def run_loop(cycle, *, max_seconds=19800, interval=300,
             cutoff=updater.parse_stamp(EVENT_END).timestamp(),
             clock=time.time, sleep=time.sleep):
    """Run immediately, then at 300s start intervals, respecting source cooldown."""
    started = clock()
    deadline = min(started + max_seconds, cutoff)
    next_poll, count = started, 0
    while clock() < deadline:
        if clock() < next_poll:
            sleep(max(0, min(60, next_poll - clock(), deadline - clock())))
            continue
        cycle_start = clock()
        try:
            retry = cycle()
        except subprocess.CalledProcessError as error:
            # A temporary GitHub transport failure must not end the collector.
            # Any local commit remains in this checkout and is rebased/pushed
            # on the next cycle, including cycles that skip a throttled source.
            print(f"Publication unavailable ({error.cmd}); retrying next poll", file=sys.stderr, flush=True)
            retry = None
        count += 1
        next_poll = max(cycle_start + interval, clock(), retry or 0)
    return count


def git(*args, capture=False):
    return subprocess.run(["git", *args], check=True, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def sync_upstream(branch):
    try:
        git("pull", "--rebase", "origin", branch)
    except subprocess.CalledProcessError:
        if git("diff", "--name-only", "--diff-filter=U", capture=True).strip():
            subprocess.run(["git", "rebase", "--abort"], check=False)
            raise PublicationConflict("Publication conflicts with another edit; no overwrite attempted")
        raise


def publish(branch):
    """Stage this artifact only; abort rather than overwrite a conflicting edit."""
    dirty = git("diff", "--name-only", capture=True).splitlines()
    staged = git("diff", "--cached", "--name-only", capture=True).splitlines()
    if set(dirty + staged) - {"event-rankings.json"}:
        raise PublicationConflict("Refusing to publish unrelated working-tree changes")
    git("add", "--", "event-rankings.json")
    if git("diff", "--cached", "--name-only", capture=True).strip():
        git("commit", "-m", "Refresh published iSTEMn event rankings")
    for attempt in range(2):
        sync_upstream(branch)
        try:
            git("push", "origin", f"HEAD:{branch}")
            return
        except subprocess.CalledProcessError:
            if attempt:
                raise


def collect_once(branch):
    # A dedicated Actions checkout is used; fetch upstream before reading data.
    sync_upstream(branch)
    output = Path("event-rankings.json")
    previous = json.loads(output.read_text()) if output.exists() else {}
    result, failures = updater.refresh(previous)
    updater.save_result(output, result)
    publish(branch)
    print(f"Saved published ranking state; failed divisions in this batch={failures}; retryAt={result.get('retryAt')}", flush=True)
    return updater.parse_stamp(result["retryAt"]).timestamp() if result.get("retryAt") else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", default="main")
    parser.add_argument("--max-seconds", type=int, default=19800)
    args = parser.parse_args()
    if not 0 < args.max_seconds <= 19800:
        parser.error("max-seconds must be between 1 and 19800")
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    cycles = run_loop(lambda: collect_once(args.branch), max_seconds=args.max_seconds)
    print(f"Collector stopped at its deadline/event end after {cycles} cycles", flush=True)


if __name__ == "__main__":
    main()
