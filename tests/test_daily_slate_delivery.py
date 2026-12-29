from types import SimpleNamespace
from unittest.mock import Mock, patch
import logging
import pytest

from tests.test_full_slate_market_integrity import extract
import daily_slate_store as store


def test_fresh_feed_with_missing_provider_game_queues_only_its_tier():
    payload = {"cards": [{"date": "2026-12-15", "html": ""}]}
    start = Mock()
    env = extract({"_card_page"}, "web_api.py", {
        "_cards_for_tier": lambda *args: (100, payload),
        "time": SimpleNamespace(time=lambda: 101), "_CARDS_KEEP": 1000,
        "_sport_for": lambda slug: "NBA",
        "_college_feed_needs_upgrade": lambda *args: False,
        "_sport_in_season_for_cards": lambda sport: False,
        "_start_full_cards": start, "_ensure_live_share_image": lambda data, slug: data,
    })
    with patch.dict("sys.modules", {"slate_freshness": SimpleNamespace(current_payload=lambda data: data)}), \
         patch.object(store, "feed_status", return_value={"state": "incomplete", "missing_ids": ["NBA:2"]}):
        response, status = env["_card_page"]("nba-picks", "member", None, 0, 50)
    start.assert_called_once_with("nba-picks", "member", None)
    assert status == 200 and response["cards"] == payload["cards"]
    assert response["slateIntegrity"]["state"] == "incomplete"


def test_complete_fresh_feed_does_not_queue_another_expensive_build():
    payload = {"cards": [{"date": "2026-12-15", "html": ""}]}
    start = Mock()
    env = extract({"_card_page"}, "web_api.py", {
        "_cards_for_tier": lambda *args: (100, payload),
        "time": SimpleNamespace(time=lambda: 101), "_CARDS_KEEP": 1000,
        "_sport_for": lambda slug: "NBA",
        "_college_feed_needs_upgrade": lambda *args: False,
        "_sport_in_season_for_cards": lambda sport: False,
        "_start_full_cards": start, "_ensure_live_share_image": lambda data, slug: data,
    })
    with patch.dict("sys.modules", {"slate_freshness": SimpleNamespace(current_payload=lambda data: data)}), \
         patch.object(store, "feed_status", return_value={"state": "complete"}):
        response, status = env["_card_page"]("nba-picks", "member", None, 0, 50)
    start.assert_not_called()
    assert status == 200 and response["slateIntegrity"]["state"] == "complete"


def test_complete_saved_feed_is_not_replaced_by_partial_rebuild():
    old = {"cards": [{"html": "complete"}]}
    env = extract({"_save_cards"}, "web_api.py", {
        "_CARDS": {("nba-picks", "member"): (100, old)}, "logging": logging,
    })
    with patch.dict("sys.modules", {"slate_freshness": SimpleNamespace(current_payload=lambda data: data)}), \
         patch.object(store, "feed_status", side_effect=[
             {"state": "incomplete"}, {"state": "complete"},
         ]):
        env["_save_cards"]("nba-picks", "member", {"cards": [{"html": "partial"}]})
    assert env["_CARDS"][("nba-picks", "member")][1] is old


def test_full_background_build_uses_existing_renderer_window_not_saved_page():
    import card_pagination

    class RenderReached(Exception):
        pass

    def render(*args):
        assert card_pagination.active(), "Full feed rebuilt from a stale saved HTML page"
        raise RenderReached

    env = extract({"_build_cards"}, "web_api.py", {
        "_sport_for": lambda slug: "NBA", "_page_html": render,
    })
    with pytest.raises(RenderReached):
        env["_build_cards"]("nba-picks", "guest", None, "fixture.test", None)
