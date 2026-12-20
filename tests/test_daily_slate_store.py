from copy import deepcopy
from datetime import datetime
import time

import pytest

import daily_slate_store as store
import verified_event_times
from daily_slate_integrity import source_manifest
from tests.test_daily_slate_integrity import DAY, card, competition, payload


@pytest.fixture(autouse=True)
def local_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DIRECTORY", tmp_path)
    monkeypatch.setattr(verified_event_times, "DIRECTORY", tmp_path / "event-times")
    store._PARTS.clear()


def test_known_missing_identity_is_incomplete_even_if_odds_and_models_are_missing():
    store.save_manifest(source_manifest("NCAAW", payload(competition("1"), competition("2")), DAY))
    result = store.feed_status("ncaaw-picks", {"cards": [card()]}, day=DAY)
    assert result["state"] == "incomplete"
    assert result["missing_ids"] == ["NCAAW:2"]


def test_missing_and_expired_provider_evidence_never_claims_complete():
    assert store.feed_status("nba-picks", {"cards": []}, day=DAY)["state"] == "unverified"
    store.save_manifest(source_manifest("NBA", {"events": []}, DAY), captured=time.time() - store.MAX_AGE - 1)
    assert store.feed_status("nba-picks", {"cards": []}, day=DAY)["state"] == "unverified"


def test_stale_member_is_detected_without_serving_a_guest_payload_as_paid():
    paid = {"cards": []}
    guest = {"cards": [card()]}
    original = deepcopy(guest)
    result = store.feed_status("ncaaw-picks", paid, tier="member", day=DAY,
                              other_feed=lambda slug, tier: (1, guest) if tier == "guest" else None)
    assert result["state"] == "incomplete"
    assert result["tier_missing_ids"] == ["NCAAW:1"]
    assert paid == {"cards": []} and guest == original


def test_tier_comparison_does_not_require_finished_games_in_upcoming_column():
    final = dict(card(), isFinal=True)
    result = store.feed_status("ncaaw-picks", {"cards": []}, tier="member", day=DAY,
                              other_feed=lambda *args: (1, {"cards": [final]}))
    assert result["state"] == "unverified"


def test_unscoped_college_response_cannot_certify_entire_slate(monkeypatch):
    monkeypatch.setattr(store, "save_manifest", lambda *args, **kwargs: pytest.fail("ranked-only snapshot saved"))
    store.record_scoreboard(
        "https://site.api.espn.com/apis/site/v2/sports/basketball/womens-college-basketball/scoreboard",
        payload(competition()))


def test_empty_response_and_malformed_response_remain_distinct():
    store.save_manifest(source_manifest("NBA", {"events": []}, DAY))
    assert store.feed_status("nba-picks", {"cards": []}, day=DAY)["state"] == "complete"
    store.save_manifest(source_manifest("NBA", {}, DAY))
    assert store.feed_status("nba-picks", {"cards": []}, day=DAY)["state"] == "unverified"


def freeze_day(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(DAY + "T12:00:00+00:00").astimezone(tz)
    monkeypatch.setattr(store, "datetime", Clock)


def test_tennis_needs_both_atp_and_wta_responses_before_certifying_zero(monkeypatch):
    freeze_day(monkeypatch)
    base = "https://site.web.api.espn.com/apis/site/v2/sports/tennis"
    store.record_scoreboard(base + "/atp/scoreboard", {"events": []})
    assert store.load_manifest("TENNIS", DAY) is None
    store.record_scoreboard(base + "/wta/scoreboard", {"events": []})
    assert store.feed_status("tennis-picks", {"cards": []}, day=DAY)["state"] == "complete"


def test_capped_provider_response_is_not_certified_complete(monkeypatch):
    freeze_day(monkeypatch)
    store.record_scoreboard(
        "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?limit=1",
        payload(competition()))
    assert store.load_manifest("NBA", DAY)["verified"] is False


def test_ranked_college_response_never_overwrites_full_field_snapshot(monkeypatch):
    freeze_day(monkeypatch)
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/womens-college-basketball/scoreboard"
    store.record_scoreboard(url + "?groups=50&limit=1000", payload(competition()))
    store.record_scoreboard(url, {"events": []})
    assert store.load_manifest("NCAAW", DAY)["verified"] is True
    assert len(store.load_manifest("NCAAW", DAY)["fixtures"]) == 1


def test_older_cached_response_cannot_overwrite_newer_schedule_evidence():
    store.save_manifest(source_manifest("NBA", payload(competition()), DAY))
    store.save_manifest(source_manifest("NBA", {"events": []}, DAY), captured=time.time() - 100)
    assert len(store.load_manifest("NBA", DAY)["fixtures"]) == 1


def test_repair_attempts_are_rate_limited_per_sport_and_tier():
    store._REPAIR_AT.clear()
    assert store.allow_repair("ncaaw-picks", "member", now=100)
    assert not store.allow_repair("ncaaw-picks", "member", now=101)
    assert store.allow_repair("ncaaw-picks", "guest", now=101)
    assert store.allow_repair("nba-picks", "member", now=101)
    assert store.allow_repair("ncaaw-picks", "member", now=201)
