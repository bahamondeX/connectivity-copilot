import unittest
from datetime import datetime, timezone

from freshness import mark_freshness


class FreshnessTests(unittest.TestCase):
    now = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)

    def test_cached_facts_age_even_if_no_collector_has_run(self):
        result = mark_freshness(
            {
                "generated_at": "2026-11-16T10:00:00Z",
                "facts": [{"latest": "2026-11-16T10:00:00Z", "stale": False}],
            },
            "diagnosis",
            self.now,
        )
        self.assertTrue(result["freshness"]["stale"])
        self.assertTrue(result["facts"][0]["stale"])

    def test_fresh_answer_cannot_mask_stale_measurements(self):
        result = mark_freshness(
            {"generated_at": "2026-11-16T12:00:00Z", "evidence_latest": "2026-11-16T10:00:00Z"},
            "agent",
            self.now,
        )
        self.assertFalse(result["freshness"]["stale"])
        self.assertTrue(result["freshness"]["stale_evidence"])

    def test_missing_or_invalid_time_is_unknown_and_stale(self):
        self.assertTrue(
            mark_freshness({"generated_at": "invalid"}, "measurements", self.now)["freshness"]["stale"]
        )

    def test_recent_observations_stay_fresh(self):
        self.assertFalse(
            mark_freshness({"generated_at": "2026-11-16T11:59:00Z"}, "measurements", self.now)["freshness"][
                "stale"
            ]
        )


if __name__ == "__main__":
    unittest.main()
