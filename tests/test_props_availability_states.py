import ast
from pathlib import Path
from unittest.mock import patch

import props_navigation as nav


def test_known_soccer_games_are_not_called_no_games():
    assert nav._nav_note("no_fixtures", 0, 12, True) == "12 games · no props yet"


def test_unavailable_and_unsupported_do_not_remain_loading():
    assert nav._nav_note("unavailable", None, 0, True) == "Props unavailable"
    assert nav._nav_note("unsupported", None, 0, True) == "Props not offered"


def test_unsupported_sports_cannot_reuse_an_obsolete_building_snapshot(tmp_path):
    import props_service as service
    from types import SimpleNamespace
    site = SimpleNamespace(DATABASE=str(tmp_path / "sports.db"))
    with patch.object(service, "LEAGUES", ("UFC",)), \
         patch.object(service, "_read_snapshot", return_value={
             "payload": {"requested_date": "2099-01-01", "availability": "building"}}) as read:
        result = service.entries(site, "2099-01-01")["UFC"]
    assert result["payload"]["availability"] == "unsupported"
    assert "fighter prop markets" in result["payload"]["availability_reason"]
    read.assert_not_called()


def test_soccer_schedule_uses_all_leagues_not_only_epl():
    source = Path(__file__).resolve().parents[1] / "standalone-player-props/backend/app/data_sources.py"
    tree = ast.parse(source.read_text())
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name == "_espn_scoreboard_url"]
    env = {"LEAGUE_CONFIG": {"NBA": {"espn_sport": "basketball", "espn_league": "nba"}},
           "_espn_site_host": lambda league: "https://site.api.espn.com"}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), env)
    assert env["_espn_scoreboard_url"]("SOCCER").endswith("/soccer/all/scoreboard")
    assert "/basketball/nba/" in env["_espn_scoreboard_url"]("NBA")


def test_ufc_known_schedule_is_used_even_without_prediction_rows():
    sections = [{"league": "UFC", "date": "2099-01-01", "items": [],
                 "status": "not_loaded", "total": None}]
    with patch.object(nav, "LEAGUES", ("UFC",)), \
         patch.object(nav, "game_catalog", return_value=[
             {"league": "UFC", "id": "UFC_1", "home": "Home", "away": "Away"}]), \
         patch.object(nav, "preview", side_effect=sections), \
         patch.object(nav, "_in_season_flags", return_value={"UFC": True}), \
         patch.object(nav, "_prediction_count", return_value=0):
        result = nav.navigation("unused", "2099-01-01", {})
    assert result["sports"][0]["note"] == "1 fight · no props yet"
    assert result["complete"] is True


def test_no_schedule_is_not_claimed_to_be_verified_empty():
    with patch.object(nav, "LEAGUES", ("UFC",)), \
         patch.object(nav, "game_catalog", return_value=[]), \
         patch.object(nav, "preview", return_value={
             "league": "UFC", "date": "2099-01-01", "items": [], "status": "not_loaded", "total": None}), \
         patch.object(nav, "_in_season_flags", return_value={"UFC": True}), \
         patch.object(nav, "_prediction_count", return_value=0):
        result = nav.navigation("unused", "2099-01-01", {})
    assert result["sports"][0]["note"] == "Schedule not verified"
    assert result["complete"] is True


def test_offseason_sports_remain_above_back_to_predictions():
    source = (Path(__file__).resolve().parents[1] / "web/src/components/PropsNav.jsx").read_text()
    assert source.index("{resting.map(row)}") < source.index("Back to predictions")
    assert "sport.status === 'unsupported') return true" not in source


def test_prop_poll_timeout_replaces_building_state_with_retry_message():
    source = (Path(__file__).resolve().parents[1] / "web/src/pages/PropsPage.jsx").read_text()
    assert "else if (building)" in source
    assert "building: false, status: 'unavailable'" in source
