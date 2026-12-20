from datetime import date
import json
import sqlite3
import hashlib
from unittest.mock import Mock

import pytest

import verified_event_times as times
from results_roi import report
from tests.test_results_roi import database, add_game

DAY = "2026-12-09"
GID = "NCAAW_401918471"


@pytest.fixture(autouse=True)
def local_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(times, "DIRECTORY", tmp_path)
    times._CACHE.clear()


def evidence(home="Home", away="Away"):
    return {"events": [{"id": "401918471", "date": DAY + "T17:00:00Z", "competitions": [{
        "id": "401918471", "date": DAY + "T17:00:00Z", "competitors": [
            {"homeAway": "home", "team": {"displayName": home}},
            {"homeAway": "away", "team": {"displayName": away}},
        ],
    }]}]}


def test_lookup_requires_exact_event_date_and_participants():
    times.record_response("NCAAW", DAY, evidence(), "ESPN historical scoreboard")
    assert times.get_start("NCAAW", GID, DAY, "Home", "Away") == DAY + "T17:00:00+00:00"


def test_maintenance_refresh_is_bounded_and_never_writes_forecasts_or_quotes(database):
    add_game(database, gid=GID, day=DAY, snapshot={})
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO price_snapshots VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     ("NCAAW", GID, DAY, DAY + "T14:22:27Z", -5, 205,
                      -120, 105, -115, -105, "DraftKings"))
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    fetch = Mock(return_value=evidence())
    result = times.warm_saved_quotes(database, "NCAAW", max_requests=1, fetch=fetch, today=date(2026, 12, 15))
    assert result["requests"] == 1 and result["remaining_dates"] == 0
    assert fetch.call_count == 1
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_custom_id_requires_unique_exact_date_and_opponents():
    raw = evidence()
    times.record_response("NCAAW", DAY, raw, "ESPN")
    assert times.get_start("NCAAW", "local_schedule", DAY, "Home", "Away")
    other = json.loads(json.dumps(raw["events"][0]))
    other["id"] = other["competitions"][0]["id"] = "401918472"
    raw["events"].append(other)
    times.record_response("NCAAW", DAY, raw, "ESPN")
    assert times.get_start("NCAAW", "local_schedule", DAY, "Home", "Away") is None
    assert times.get_start("NCAAW", GID, DAY, "Different", "Away") is None
    assert times.get_start("NCAAW", GID, "2026-12-10", "Home", "Away") is None
    assert times.get_start("NCAAW", "NCAAW_999", DAY, "Home", "Away") is None


def test_lookup_never_treats_bad_or_missing_evidence_as_a_start():
    assert times.get_start("NCAAW", GID, DAY, "Home", "Away") is None
    assert times.record_response("NCAAW", DAY, {}, "unavailable") == 0
    assert times.get_start("NCAAW", GID, DAY, "Home", "Away") is None


def test_verified_time_recovers_real_intraday_quote_without_postgame_price(database):
    add_game(database, gid=GID, day=DAY, snapshot={})
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO price_snapshots VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     ("NCAAW", GID, DAY, DAY + "T14:22:27Z", -5, 205,
                      -120, 105, -115, -105, "DraftKings"))
        conn.execute("INSERT INTO price_snapshots VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     ("NCAAW", GID, DAY, DAY + "T18:00:00Z", -8, 210,
                      -200, 175, -200, 175, "DraftKings"))
    assert report(database, "NCAAW", date(2026, 12, 15))["Last 7 Days"][("Spread", "Prediction Lab")]["graded"] == 0
    times.record_response("NCAAW", DAY, evidence(), "ESPN historical scoreboard")
    row = report(database, "NCAAW", date(2026, 12, 15))["Last 7 Days"][("Spread", "Prediction Lab")]
    assert row["graded"] == 1
    assert row["roi_pct"] == 83.33  # Only the saved 14:22 quote, before the verified 17:00 start.


def test_unknown_quote_timezone_is_not_assumed_to_be_utc(database):
    add_game(database, gid=GID, day=DAY, snapshot={})
    times.record_response("NCAAW", DAY, evidence(), "ESPN historical scoreboard")
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO price_snapshots VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     ("NCAAW", GID, DAY, DAY + " 15:00:00", -5, 205,
                      -120, 105, -115, -105, "DraftKings"))
    row = report(database, "NCAAW", date(2026, 12, 15))["Last 7 Days"][("Spread", "Prediction Lab")]
    assert row["graded"] == 0


def test_older_collector_payload_cannot_restore_an_outdated_later_start():
    latest = evidence()
    older = evidence()
    older["events"][0]["competitions"][0]["date"] = DAY + "T19:00:00Z"
    times.record_response("NCAAW", DAY, latest, "fresh", observed_at=200)
    times.record_response("NCAAW", DAY, older, "stale cache", observed_at=100)
    assert times.get_start("NCAAW", GID, DAY, "Home", "Away") == DAY + "T17:00:00+00:00"
