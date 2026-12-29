from copy import deepcopy
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch

import blog_matchup_facts as facts
from blog_presentation import public_blog_post


def history():
    return [
        {"date": "2026-12-12", "opponent": "First Opponent", "scored": 82, "allowed": 73},
        {"date": "2026-12-09", "opponent": "Second Opponent", "scored": 71, "allowed": 75},
        {"date": "2026-12-06", "opponent": "Third Opponent", "scored": 88, "allowed": 68},
    ]


def test_preview_is_short_factual_unique_and_does_not_duplicate_intro():
    post = {"sport_tag": "NCAAW", "away": "Away University", "home": "Home University",
            "date": "2026-12-15", "slug": "away-home-preview-2026-12-15",
            "title": "Away vs Home — Game Preview",
            "body": ["Repeated filler.", "Repeated filler."],
            "sections": {"intro": ["Repeated filler."], "game_info": {"time": "7:00 PM ET"}},
            "related": [], "news_items": []}
    original = deepcopy(post)
    with patch.object(facts, "recent_games", return_value=history()):
        result = public_blog_post(post)
    text = " ".join(result["body"])
    assert 150 <= len(text.split()) <= 250
    assert "82–73" in text
    assert "lost 75–71" in text
    assert "Repeated filler" not in text
    assert "December 15, 2026" in text
    assert post == original
    assert result["sections"]["injuries"] == []
    assert result["sections"]["models"] == []
    assert len(result["body"]) == len(set(result["body"]))


def test_no_facts_means_na_not_invented_stats_or_word_count_padding():
    with patch.object(facts, "recent_games", return_value=[]):
        result = facts.concise_basketball_preview("NBA", "Away", "Home", "2026-12-15")
    assert all("N/A" in paragraph for paragraph in result["recent"])
    assert result["analysis"] == []


def test_one_missing_team_does_not_discard_the_other_teams_verified_facts():
    def get(sport, team, limit=3, before_date=""):
        return [] if team == "Missing University" else (history() + [
            {"date": "2026-12-03", "opponent": "Fourth Opponent", "scored": 80, "allowed": 72},
            {"date": "2026-11-30", "opponent": "Fifth Opponent", "scored": 75, "allowed": 70},
        ])[:limit]
    with patch.object(facts, "recent_games", side_effect=get):
        result = facts.concise_basketball_preview(
            "NCAAW", "Missing University", "Known University", "2026-12-15")
    text = " ".join(result["intro"] + result["recent"] + result["analysis"])
    assert "Missing University recent form: N/A" in text
    assert "Fourth Opponent" in text and "Fifth Opponent" in text
    assert "not a full-season record" in text
    assert 150 <= len(text.split()) <= 250


def test_recent_games_exclude_matchup_date_and_later_results(monkeypatch):
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        path = Path(folder) / "games.sqlite"
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE games(sport,game_id,game_date,home_team_id,away_team_id,home_score,away_score)")
            conn.executemany("INSERT INTO games VALUES('NCAAW',?,?, 'Home','Away',80,70)",
                             [(str(n), day) for n, day in enumerate(("2026-12-14", "2026-12-15", "2026-12-16"))])
        monkeypatch.setattr(facts, "_db_path", lambda: path)
        facts.recent_games.cache_clear()
        rows = facts.recent_games("NCAAW", "Home", before_date="2026-12-15")
        assert [row["date"] for row in rows] == ["2026-12-14"]
        facts.recent_games.cache_clear()
