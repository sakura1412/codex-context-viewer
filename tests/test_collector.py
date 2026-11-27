import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "codex-context-viewer"))
from resources.collector import Collector, estimate

SESSION = "00000000-0000-7000-a000-000000000001"
FORK = "00000000-0000-7000-a000-000000000002"
WHEN = "2026-11-27T04:00:00Z"


def usage(count):
    return {"input_tokens": count - 10, "cached_input_tokens": 20,
            "output_tokens": 10, "reasoning_output_tokens": 2, "total_tokens": count}


def event(kind, payload):
    return json.dumps({"timestamp": WHEN, "type": kind, "payload": payload}) + "\n"


def count(last, cumulative, rate_limits=None):
    return event("event_msg", {"type": "token_count", "info": {
        "last_token_usage": usage(last), "total_token_usage": usage(cumulative),
        "model_context_window": 400_000,
    }, "rate_limits": rate_limits})


def modern(turn, response, tokens, cumulative, owner=SESSION):
    return event("token_usage_record", {
        "turn_id": turn, "response_id": response, "thread_id": owner,
        "usage": usage(tokens), "thread_token_usage": usage(cumulative),
    })


class CollectorTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name)
        (self.home / "sessions").mkdir()
        (self.home / "archived_sessions").mkdir()
        self.collector = Collector(self.home)

    def path(self, session=SESSION):
        return self.home / "sessions" / f"rollout-2026-11-27T00-00-00-{session}.jsonl"

    def test_mixed_batched_usage_and_legacy_turn(self):
        rate = {"limit_id": "codex", "primary": {"used_percent": 30, "window_minutes": 300}}
        self.path().write_text(
            event("session_meta", {"source": "vscode", "originator": "Codex Desktop"})
            + event("turn_context", {"turn_id": "legacy", "model": "gpt-6.2-sol"})
            + count(95, 95)
            + event("turn_context", {"turn_id": "modern", "model": "gpt-6.2-astra"})
            + modern("modern", "r1", 150, 245)
            + modern("modern", "r2", 220, 465)
            + modern("modern", "r2", 220, 465)
            + count(220, 460, rate)
            + event("event_msg", {"type": "task_complete", "turn_id": "modern",
                                  "duration_ms": 2000, "time_to_first_token_ms": 500})
        )
        snapshot = self.collector.snapshot()
        session = snapshot["sessions"][0]
        self.assertEqual(session["context"]["used"], 220)
        self.assertEqual(session["timing"]["speed"], 10)
        self.assertEqual(session["timing"]["ttft"], 500)
        self.assertEqual(session["total"][-1], 465)
        self.assertEqual(snapshot["models"]["gpt-6.2-astra"]["desktop"]["priced"], 370)
        self.assertEqual(next(iter(snapshot["days"].values()))["desktop"]["usage"][-1], 465)
        self.assertEqual(snapshot["rates"][0]["windows"][0]["window_minutes"], 300)

    def test_incremental_partial_record_and_archive_move(self):
        path = self.path()
        line = modern("active", "r1", 100, 100)
        path.write_text(event("session_meta", {"source": "cli"}) + line[:-1])
        self.assertEqual(self.collector.snapshot()["sessions"], [])
        with path.open("a") as output:
            output.write(line[-1:])
        self.assertEqual(self.collector.snapshot()["sessions"][0]["total"][-1], 100)
        shutil.move(path, self.home / "archived_sessions" / path.name)
        snapshot = self.collector.snapshot()
        self.assertEqual(snapshot["files"], 1)
        self.assertEqual(snapshot["sessions"][0]["source"], "cli")
        self.assertEqual(snapshot["sessions"][0]["total"][-1], 100)

    def test_fork_replayed_responses_count_only_once(self):
        original = event("turn_context", {"turn_id": "turn", "model": "gpt-6.2-sol"})
        original += modern("turn", "shared", 100, 100) + count(100, 100)
        self.path().write_text(original)
        self.path(FORK).write_text(original + modern("turn", "new", 150, 150, owner=FORK))
        data = self.collector.snapshot()
        self.assertEqual(sum(row["total"][-1] for row in data["sessions"]), 250)
        self.assertEqual(next(iter(data["days"].values()))["other"]["usage"][-1], 250)

    def test_standard_cost_subsets_and_long_context(self):
        self.assertAlmostEqual(estimate("gpt-6.2-sol", (300_000, 50_000, 10_000, 1_000, 500, 301_000)), 1.035)
        self.assertIsNone(estimate("unknown", (100, 0, 0, 10, 0, 110)))


if __name__ == "__main__":
    unittest.main()
