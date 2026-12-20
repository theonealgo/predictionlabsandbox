import ast
from copy import deepcopy
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from espn_full_slate import full_scoreboard_url, expand_capped_scoreboard, posted_odds, without_legacy_estimates
from market_quote_fallback import fill_same_day_moneylines

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/"
WOMEN = BASE + "womens-college-basketball/scoreboard"


def extract(names, filename="NHL77FINAL.py", namespace=None):
    tree = ast.parse((ROOT / filename).read_text())
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    for node in nodes:
        node.decorator_list = []
    env = namespace if namespace is not None else {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), filename, "exec"), env)
    return env


class FullSlateTests(unittest.TestCase):
    def test_legacy_estimate_withheld_but_verified_espn_price_preserved(self):
        row = {"home_moneyline": -9900, "away_moneyline": 1814,
               "spread": -32.5, "total": 126.5, "source": "pl_book_odds_api"}
        clean = without_legacy_estimates(row)
        self.assertIsNone(clean["home_moneyline"])
        self.assertEqual(clean["spread"], row["spread"])
        verified = dict(row, source="ESPN Core API: DraftKings")
        self.assertEqual(without_legacy_estimates(verified), verified)
        self.assertEqual(row["home_moneyline"], -9900)

    def test_kalshi_fills_only_missing_prices_after_espn(self):
        pred = {"game_date": "2026-12-15", "home_team_id": "Home",
                "away_team_id": "Away", "book_home_moneyline": -150,
                "book_spread": -4.5, "ensemble_prob": 61, "lock_card_json": "unchanged"}
        quotes = {("2026-12-15", "Away", "Home"): {
            "away": {"bid": "0.39", "ask": "0.41"},
            "home": {"bid": "0.59", "ask": "0.61"}}}
        result = fill_same_day_moneylines("NCAAW", [pred], Mock(return_value=quotes), today="2026-12-15")
        self.assertEqual(result, [pred])
        self.assertEqual(pred["book_home_moneyline"], -150)
        self.assertEqual(pred["book_away_moneyline"], 144)
        self.assertEqual(pred["book_spread"], -4.5)
        self.assertEqual(pred["lock_card_json"], "unchanged")
        self.assertEqual(pred["ensemble_prob"], 61)

    def test_kalshi_skips_finals_other_dates_and_golf_outrights(self):
        fetch = Mock(side_effect=AssertionError("must not fetch"))
        preds = [{"game_date": "2026-12-14"}, {"game_date": "2026-12-16"},
                 {"game_date": "2026-12-15", "home_score": 0}]
        self.assertEqual(fill_same_day_moneylines("NCAAW", preds, fetch, today="2026-12-15"), [])
        for sport in ("GOLF",):
            self.assertEqual(fill_same_day_moneylines(sport, [{"game_date": "2026-12-15"}], fetch, today="2026-12-15"), [])

    def test_soccer_contracts_are_not_normalized_into_false_two_way_prices(self):
        pred = {"game_date": "2026-12-15", "home_team_id": "Home", "away_team_id": "Away"}
        quotes = {("2026-12-15", "Away", "Home"): {
            "away": {"bid": "0.28", "ask": "0.30"}, "home": {"bid": "0.33", "ask": "0.35"}}}
        fill_same_day_moneylines("SOCCER", [pred], Mock(return_value=quotes), today="2026-12-15")
        self.assertEqual(pred["book_away_moneyline"], 233)
        self.assertEqual(pred["book_home_moneyline"], 186)
        self.assertNotIn("book_draw_moneyline", pred)

    def test_kalshi_without_usable_two_sided_quote_keeps_na(self):
        pred = {"game_date": "2026-12-15", "home_team_id": "Home", "away_team_id": "Away"}
        original = deepcopy(pred)
        for quotes in ({}, {("2026-12-15", "Away", "Home"): {
                "away": {"bid": "0", "ask": "0.01"}, "home": {"bid": "0.99", "ask": "1"}}}):
            self.assertEqual(fill_same_day_moneylines("NHL", [pred], Mock(return_value=quotes), today="2026-12-15"), [])
            self.assertEqual(pred, original)

    def test_both_colleges_request_all_teams_not_ranked_only(self):
        for league in ("mens-college-basketball", "womens-college-basketball"):
            url = full_scoreboard_url(BASE + league + "/scoreboard?dates=20261215&limit=200")
            query = parse_qs(urlsplit(url).query)
            self.assertEqual(query["dates"], ["20261215"])
            self.assertEqual(query["groups"], ["50"])
            self.assertEqual(query["limit"], ["1000"])
            self.assertEqual(full_scoreboard_url(url), url)

    def test_other_sports_and_non_scoreboard_requests_unchanged(self):
        for url in (BASE + "nba/scoreboard?dates=20261215",
                    BASE + "womens-college-basketball/summary?event=1",
                    "https://example.com/womens-college-basketball/scoreboard"):
            self.assertEqual(full_scoreboard_url(url), url)

    def test_capped_range_fetches_daily_and_deduplicates(self):
        payload = {"events": [{"id": str(n)} for n in range(1000)], "leagues": ["keep"]}
        fetch = Mock(side_effect=[{"events": [{"id": "1"}, {"id": "1000"}]},
                                  {"events": [{"id": "1001"}]}])
        url = full_scoreboard_url(WOMEN + "?dates=20261215-20261216")
        result = expand_capped_scoreboard(url, payload, fetch)
        self.assertEqual(len(result["events"]), 1002)
        self.assertEqual(result["leagues"], ["keep"])
        self.assertEqual(fetch.call_count, 2)
        for call in fetch.call_args_list:
            self.assertNotIn("-", parse_qs(urlsplit(call.args[0]).query)["dates"][0])

    def test_daily_and_uncapped_boards_make_no_extra_requests(self):
        fetch = Mock(side_effect=AssertionError("unexpected request"))
        for dates in ("20261215", "20261215-20261216"):
            payload = {"events": [{"id": str(n)} for n in range(32)]}
            result = expand_capped_scoreboard(full_scoreboard_url(WOMEN + "?dates=" + dates), payload, fetch)
            self.assertIs(result, payload)

    def test_failed_day_retains_available_games(self):
        payload = {"events": [{"id": str(n)} for n in range(1000)]}
        fetch = Mock(side_effect=RuntimeError("offline"))
        result = expand_capped_scoreboard(full_scoreboard_url(
            WOMEN + "?dates=20261215-20261216"), payload, fetch)
        self.assertEqual(result["events"], payload["events"])

    def test_exact_posted_spread_total_without_inventing_ml(self):
        result = posted_odds({"odds": [{"spread": -72.5, "overUnder": 157.5,
                                       "provider": {"name": "DraftKings"}}]})
        self.assertEqual(result["book_spread"], -72.5)
        self.assertEqual(result["book_total"], 157.5)
        self.assertNotIn("book_home_moneyline", result)
        self.assertNotIn("book_away_moneyline", result)

    def test_flat_and_nested_posted_moneylines(self):
        for odds in ({"homeTeamOdds": {"moneyLine": -160}, "awayTeamOdds": {"moneyLine": 140}},
                     {"moneyline": {"home": {"close": {"odds": "-160"}},
                                    "away": {"close": {"odds": "+140"}}}}):
            result = posted_odds({"odds": [odds]})
            self.assertEqual(result["book_home_moneyline"], -160)
            self.assertEqual(result["book_away_moneyline"], 140)

    def test_skip_live_and_nonfinite_prices(self):
        self.assertEqual(posted_odds({"odds": [
            {"provider": {"name": "ESPN Live"}, "spread": -3},
            {"spread": "nan", "overUnder": "inf"}]}), {})

    def test_malformed_optional_odds_do_not_break_a_slate(self):
        for competition in (None, {"odds": 7}, {"odds": [None, {
                "provider": "unknown", "moneyline": 5, "pointSpread": -3,
                "homeTeamOdds": "unavailable", "overUnder": 140.5}]}):
            result = posted_odds(competition)
            self.assertIsInstance(result, dict)

    def test_actual_cached_get_normalizes_before_cache_lookup(self):
        response = Mock(status_code=200, content=b"fixture")
        response.json.return_value = {"events": [{"id": str(n)} for n in range(32)]}
        env = extract({"_cached_get"}, namespace={
            "_time": SimpleNamespace(time=lambda: 100),
            "_API_CACHE": {}, "_API_TTL": 900,
            "requests": SimpleNamespace(get=Mock(return_value=response)),
            "_trim_cache": Mock(), "_trim_api_cache_bytes": Mock(),
        })
        result = env["_cached_get"](WOMEN + "?dates=20261215")
        self.assertEqual(len(result["events"]), 32)
        url = env["requests"].get.call_args.args[0]
        self.assertEqual(parse_qs(urlsplit(url).query)["groups"], ["50"])
        env["_cached_get"](WOMEN + "?dates=20261215")
        self.assertEqual(env["requests"].get.call_count, 1)

    def test_all_duplicated_loaders_preserve_embedded_market_odds(self):
        tree = ast.parse((ROOT / "NHL77FINAL.py").read_text())
        loaders = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                   and n.name.startswith("get_upcoming_predictions")]
        self.assertEqual(len(loaders), 13)
        for loader in loaders:
            self.assertTrue(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                                and n.func.id == "_scoreboard_posted_odds"
                                for n in ast.walk(loader)), loader.name)

    def test_no_moneyline_estimate_and_no_historical_mutation(self):
        env = extract({"_ensure_book_moneylines"})
        for sport in ("NCAAW", "NCAAB", "NHL", "NBA", "NFL", "MLB", "WNBA", "NCAAF", "SOCCER"):
            card = {"game_id": sport + "_1", "book_spread": -72.5, "ensemble_prob": 62}
            env["_ensure_book_moneylines"](card)
            self.assertNotIn("book_home_moneyline", card)
        card = {"book_ml_estimated": True, "book_home_moneyline": -9900,
                "book_away_moneyline": 1814, "book_spread": -32.5, "ensemble_prob": 62}
        env["_ensure_book_moneylines"](card)
        self.assertIsNone(card["book_home_moneyline"])
        self.assertEqual(card["ensemble_prob"], 62)
        final = dict(card, home_score=90, book_home_moneyline=-9900)
        original = deepcopy(final)
        env["_ensure_book_moneylines"](final)
        self.assertEqual(final, original)

    def test_college_feed_upgrade_does_not_affect_other_sports(self):
        env = extract({"_college_feed_needs_upgrade"}, "web_api.py",
                      {"_COLLEGE_SLATE_VERSION": 1})
        fn = env["_college_feed_needs_upgrade"]
        self.assertTrue(fn("ncaaw-picks", {"cards": [{}] * 4}))
        self.assertTrue(fn("ncaab-picks", {}))
        self.assertFalse(fn("ncaaw-picks", {"collegeSlateVersion": 1}))
        self.assertFalse(fn("nhl-picks", {}))

    def test_four_game_cached_feed_schedules_upgrade_and_still_serves_cards(self):
        payload = {"cards": [{"date": "2026-12-15", "html": ""}] * 4}
        start = Mock()
        env = extract({"_college_feed_needs_upgrade", "_card_page"}, "web_api.py", {
            "_COLLEGE_SLATE_VERSION": 1,
            "_cards_for_tier": lambda *args: (100, payload),
            "time": SimpleNamespace(time=lambda: 101),
            "_CARDS_KEEP": 604800,
            "_sport_for": lambda slug: "NCAAW",
            "_sport_in_season_for_cards": lambda sport: False,
            "_start_full_cards": start,
            "_ensure_live_share_image": lambda data, slug: data,
            "_stamp_college_market_odds": lambda cards, sport: cards,
        })
        with patch.dict("sys.modules", {
            "slate_freshness": SimpleNamespace(current_payload=lambda data: data),
            "h2h_last3": SimpleNamespace(stamp_card_list=lambda cards: None),
        }):
            result, status = env["_card_page"]("ncaaw-picks", "member", object(), 0, 50)
        self.assertEqual(status, 200)
        self.assertEqual(len(result["cards"]), 4)
        self.assertTrue(result["upgrading"])
        start.assert_called_once()

    def test_book_builders_do_not_generate_moneylines(self):
        for filename in ("pl_book_odds_api.py", "sport_variants/nhl/pl_book_odds_api.py"):
            spec = importlib.util.spec_from_file_location("book_integrity_fixture", ROOT / filename)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            item = {"spread": -32.5, "overUnder": 126.5,
                    "provider": {"name": "DraftKings"}}
            with patch.object(module, "_fetch_core_odds_item", return_value=item), \
                 patch.object(module, "_ml_from_spread_fallback", side_effect=AssertionError("estimated ML")), \
                 patch.object(module, "_build_row_from_odds_api_nhl", return_value=None):
                row = module.build_pl_book_odds("NCAAW", "NCAAW_401123456", "Home", "Away", "2026-12-15")
            self.assertEqual(row["spread"], -32.5)
            self.assertIsNone(row["home_moneyline"])
            self.assertIsNone(row["away_moneyline"])


if __name__ == "__main__":
    unittest.main()
