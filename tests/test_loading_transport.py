import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import requests

import nhl_api
import runtime_env


def response(status, payload=None):
    result = requests.Response()
    result.status_code = status
    result.url = "https://site.api.espn.com/test"
    result._content = b"{}"
    result.json = Mock(return_value=payload)
    return result


def payload():
    return {"events": [{
        "id": "401123456", "date": "2026-12-16T01:00Z",
        "status": {"type": {"name": "STATUS_SCHEDULED"}},
        "competitions": [{"competitors": [
            {"homeAway": "home", "team": {"displayName": "Home", "abbreviation": "HOM"}, "score": "0"},
            {"homeAway": "away", "team": {"displayName": "Away", "abbreviation": "AWY"}, "score": "0"},
        ]}],
    }]}


class LoadingTests(unittest.TestCase):
    def setUp(self):
        self.cache = patch.dict(nhl_api._SCHEDULE_CACHE, clear=True)
        self.cache.start()
        self.addCleanup(self.cache.stop)

    def test_primary_403_uses_alternate_and_keeps_real_scheduled_games(self):
        with patch.object(nhl_api.requests, "get", side_effect=[
            response(403), response(200, payload()),
        ]) as get:
            games = nhl_api.NHLAPI().get_schedule("2026-12-15")
        self.assertEqual(len(games), 1)
        self.assertIn("site.web.api.espn.com", get.call_args_list[1].args[0])
        self.assertEqual(games[0]["game_date"], "2026-12-15")
        self.assertIsNone(games[0]["home_score"])

    def test_repeated_builders_share_cached_schedule_without_mutating_it(self):
        with patch.object(nhl_api.requests, "get", return_value=response(200, payload())) as get:
            first = nhl_api.NHLAPI().get_schedule("2026-12-15")
            first[0]["game_id"] = "changed by renderer"
            second = nhl_api.NHLAPI().get_schedule("2026-12-15")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(second[0]["game_id"], "NHL_401123456")

    def test_provider_failure_retains_recent_verified_schedule(self):
        url = nhl_api.NHLAPI().base_url + "/scoreboard?dates=20261215"
        nhl_api._SCHEDULE_CACHE[url] = (time.monotonic() - 301, payload())
        with patch.object(nhl_api.requests, "get", return_value=response(403)):
            self.assertEqual(len(nhl_api.NHLAPI().get_schedule("2026-12-15")), 1)

    def test_verified_empty_schedule_is_not_a_transport_failure(self):
        with patch.object(nhl_api.requests, "get", return_value=response(200, {"events": []})) as get:
            self.assertEqual(nhl_api.NHLAPI().get_schedule("2026-12-15"), [])
        self.assertEqual(get.call_count, 1)

    def test_local_environment_preserves_explicit_port(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            (root / ".env.local").write_text("PORT=9999\nPL_TEST_FILE_SETTING=present\n")
            with patch.object(runtime_env, "__file__", str(root / "runtime_env.py")), \
                 patch.dict(os.environ, {"PORT": "5133"}):
                path = runtime_env.load_environment()
                self.assertEqual(path, root / ".env.local")
                self.assertEqual(os.environ["PORT"], "5133")
                self.assertEqual(os.environ["PL_TEST_FILE_SETTING"], "present")


if __name__ == "__main__":
    unittest.main()
