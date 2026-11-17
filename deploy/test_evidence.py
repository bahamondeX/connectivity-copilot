import json
import unittest

from evidence import bounded_evidence


class EvidenceTests(unittest.TestCase):
    def evidence(self, count=500):
        return {
            "query_id": "verified-query",
            "generated_at": "2026-11-16T12:00:00+00:00",
            "window_hours": 24,
            "limit": 500,
            "truncated_possible": True,
            "items": [
                {
                    "id": str(i),
                    "target": "https://" + ("voz." if i % 2 else "") + "oscarbahamonde.com/",
                    "vantage": "us-east-1",
                    "mode": "live",
                    "status": "ok",
                    "observed_at": "2026-11-16T11:00:00+00:00",
                    "end_to_end_ms": i,
                    "body": "untrusted content",
                }
                for i in range(count)
            ],
        }

    def test_large_evidence_retains_provenance_and_reports_omissions(self):
        result = bounded_evidence(self.evidence(), max_chars=5000)
        self.assertEqual(result["query_id"], "verified-query")
        self.assertEqual(result["generated_at"], "2026-11-16T12:00:00+00:00")
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 5000)
        self.assertEqual(result["omitted_item_count"] + result["model_item_count"], 500)
        self.assertTrue(result["truncated_possible"])
        self.assertEqual(sum(x["returned_samples"] for x in result["summary_of_returned_rows"]), 500)
        self.assertEqual(len({x["target"] for x in result["items"]}), 2)
        self.assertTrue(all("body" not in row for row in result["items"]))

    def test_small_evidence_is_not_cut(self):
        result = bounded_evidence(self.evidence(2))
        self.assertEqual(result["omitted_item_count"], 0)
        self.assertEqual(result["model_item_count"], 2)

    def test_empty_evidence(self):
        result = bounded_evidence(self.evidence(0))
        self.assertEqual(result["items"], [])
        self.assertEqual(result["summary_of_returned_rows"], [])

    def test_oversized_metadata_fails_without_cutting_provenance(self):
        with self.assertRaises(ValueError):
            bounded_evidence(self.evidence(0), max_chars=30)


if __name__ == "__main__":
    unittest.main()
