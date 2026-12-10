import importlib.util
import io
import pathlib
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

spec = importlib.util.spec_from_file_location("vod", pathlib.Path(__file__).with_name("yt_catalog.py"))
vod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vod)

class QuotaTests(unittest.TestCase):
    def setUp(self):
        vod.units = vod.search_calls = 0
        vod.api_stopped = vod.search_stopped = False
        vod.KEY = "synthetic-test-key"

    def test_budget_before_request(self):
        with patch.object(vod, "UNIT_LIMIT", 1), patch.object(vod, "get", return_value="{}") as get:
            vod.api("videos?part=id")
            with self.assertRaises(vod.QuotaError):
                vod.api("videos?part=id")
            self.assertEqual(get.call_count, 1)

    def test_search_limit_preserves_metadata(self):
        with patch.object(vod, "SEARCH_LIMIT", 1), patch.object(vod, "get", return_value="{}") as get:
            vod.api("search?part=id", 100)
            with self.assertRaises(vod.SearchQuotaError):
                vod.api("search?part=id", 100)
            vod.api("videos?part=id")
            self.assertEqual(get.call_count, 2)

    def test_quota_failure_stops_and_hides_key(self):
        err = HTTPError("https://example.invalid/?key=synthetic-test-key", 403, "Forbidden", {}, io.BytesIO(b'{"error":{"errors":[{"reason":"quotaExceeded"}]}}'))
        with patch.object(vod, "get", side_effect=err) as get:
            with self.assertRaises(vod.QuotaError) as cm:
                vod.api("videos?part=id")
            self.assertNotIn("synthetic-test-key", str(cm.exception))
            with self.assertRaises(vod.QuotaError):
                vod.api("videos?part=id")
            self.assertEqual(get.call_count, 1)

if __name__ == "__main__":
    unittest.main()
