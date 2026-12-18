import unittest
import subprocess
from unittest.mock import patch

import collect_event_rankings as collector


class Clock:
    def __init__(self): self.value = 0; self.sleeps = []
    def time(self): return self.value
    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.value += seconds


class CollectorTests(unittest.TestCase):
    def test_polls_every_300_seconds_and_stops_at_job_deadline(self):
        clock, calls = Clock(), []
        def cycle(): calls.append(clock.time())
        count = collector.run_loop(cycle, max_seconds=601, cutoff=9999, clock=clock.time, sleep=clock.sleep)
        self.assertEqual(calls, [0, 300, 600])
        self.assertEqual(count, 3)
        self.assertEqual(clock.value, 601)
        self.assertLessEqual(max(clock.sleeps), 60)

    def test_source_cooldown_extends_poll_interval(self):
        clock, calls = Clock(), []
        def cycle(): calls.append(clock.time()); return 900 if len(calls) == 1 else None
        collector.run_loop(cycle, max_seconds=1000, cutoff=9999, clock=clock.time, sleep=clock.sleep)
        self.assertEqual(calls, [0, 900])

    def test_event_end_prevents_further_cycles(self):
        clock, calls = Clock(), []
        def cycle(): calls.append(clock.time())
        collector.run_loop(cycle, max_seconds=999, cutoff=450, clock=clock.time, sleep=clock.sleep)
        self.assertEqual(calls, [0, 300])
        self.assertEqual(clock.value, 450)

    def test_already_ended_event_makes_no_requests(self):
        def cycle(): self.fail("Event is over")
        self.assertEqual(collector.run_loop(cycle, cutoff=0, clock=lambda: 1), 0)

    def test_request_duration_does_not_add_drift_to_five_minute_interval(self):
        clock, calls = Clock(), []
        def cycle(): calls.append(clock.time()); clock.value += 40
        collector.run_loop(cycle, max_seconds=601, cutoff=9999, clock=clock.time, sleep=clock.sleep)
        self.assertEqual(calls, [0, 300, 600])

    def test_publish_rejects_unrelated_staged_changes(self):
        with patch.object(collector, "git", side_effect=["index.html\n", ""]):
            with self.assertRaisesRegex(RuntimeError, "unrelated"):
                collector.publish("main")

    def test_transport_failure_retries_next_poll(self):
        clock, calls = Clock(), []
        def cycle():
            calls.append(clock.time())
            if len(calls) == 1:
                raise subprocess.CalledProcessError(1, ["git", "push"])
        collector.run_loop(cycle, max_seconds=301, cutoff=9999, clock=clock.time, sleep=clock.sleep)
        self.assertEqual(calls, [0, 300])

    def test_pending_commit_is_pushed_even_without_new_data_diff(self):
        with patch.object(collector, "git", return_value="") as git:
            collector.publish("main")
        self.assertIn(unittest.mock.call("push", "origin", "HEAD:main"), git.call_args_list)
        self.assertFalse(any(call.args[0] == "commit" for call in git.call_args_list))

    def test_conflict_is_aborted_and_is_fatal(self):
        failure = subprocess.CalledProcessError(1, ["git", "pull"])
        with patch.object(collector, "git", side_effect=[failure, "event-rankings.json\n"]), patch.object(collector.subprocess, "run") as run:
            with self.assertRaises(collector.PublicationConflict):
                collector.sync_upstream("main")
        run.assert_called_once_with(["git", "rebase", "--abort"], check=False)


if __name__ == "__main__":
    unittest.main()
