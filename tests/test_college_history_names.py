import sqlite3

from college_history_names import names_for
from h2h_last3 import _last3
import blog_matchup_facts as facts


def test_regis_history_never_includes_the_unrelated_colorado_school():
    with sqlite3.connect(":memory:") as conn:
        conn.execute("CREATE TABLE games(sport,game_id,game_date,home_team_id,away_team_id,home_score,away_score)")
        conn.executemany("INSERT INTO games VALUES('NCAAB',?,?,?,?,?,?)", [
            ("old", "2025-12-09", "Holy Cross Crusaders", "Regis Pride", 69, 47),
            ("other-school", "2026-11-03", "Wyoming Cowboys", "Regis University REGIS UNIVERSITY", 95, 48),
            ("same-day", "2026-12-15", "Stonehill Skyhawks", "Regis College Pride", 100, 46),
        ])
        assert _last3(conn, "NCAAB", "Regis College Pride", "2026-12-15") == [(47, 69)]
    assert names_for("NCAAW", "Regis Pride") == ("Regis Pride",)


def test_fisher_blog_history_uses_verified_alias_and_keeps_the_real_date(tmp_path, monkeypatch):
    path = tmp_path / "history.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE games(sport,game_id,game_date,home_team_id,away_team_id,home_score,away_score)")
        conn.execute("INSERT INTO games VALUES('NCAAB','old','2025-12-10','UMass Lowell River Hawks','Fisher College Eagles',122,73)")
    monkeypatch.setattr(facts, "_db_path", lambda: path)
    facts.recent_games.cache_clear()
    try:
        assert facts.recent_games("NCAAB", "Fisher Eagles", before_date="2026-12-16") == [
            {"date": "2025-12-10", "opponent": "UMass Lowell River Hawks", "scored": 73, "allowed": 122}]
    finally:
        facts.recent_games.cache_clear()


def test_missing_college_history_is_not_a_first_meeting_claim(monkeypatch):
    import h2h_last3 as h2h
    monkeypatch.setattr(h2h, "_open_db", lambda: (None, False))
    monkeypatch.setattr(h2h, "h2h_text", lambda gid, card: None)
    card = {"html": '<div data-game-id="NCAAB_missing"><span class="sf-label">H2H Last 10</span>'
                    '<span class="sf-val">First meeting</span></div>'}
    h2h.stamp_card_list([card])
    assert "N/A — prior team final scores unavailable" in card["html"]
    assert "First meeting" not in card["html"]
    assert h2h._history_unavailable("NBA_missing", card["html"]) is None


def test_missing_sql_history_does_not_erase_an_already_filled_history_value():
    import h2h_last3 as h2h
    card = '<span class="sf-label">H2H Last 10</span><span class="sf-val">151 · Home -3</span>'
    assert h2h._history_unavailable("NCAAB_one", card) is None
