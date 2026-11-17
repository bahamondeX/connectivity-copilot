import unittest

from http_semantics import classify_http, is_failure, is_redirect


class HttpSemanticsTests(unittest.TestCase):
    def test_redirect_is_distinct_from_successful_page_and_error(self):
        self.assertEqual(classify_http(302), "redirect")
        self.assertEqual(classify_http(200), "ok")
        self.assertEqual(classify_http(503), "http_error")

    def test_historical_302_is_identified_despite_old_status(self):
        self.assertTrue(is_redirect({"status": "ok", "http_status": 302.0}))
        self.assertFalse(is_redirect({"status": "error", "http_status": None}))

    def test_redirect_is_not_transport_failure(self):
        self.assertFalse(is_failure({"status": "redirect", "http_status": 302}))
        self.assertTrue(is_failure({"status": "error", "http_status": None}))


if __name__ == "__main__":
    unittest.main()
