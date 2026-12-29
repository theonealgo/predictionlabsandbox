from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import sqlite3
import sys
from types import SimpleNamespace

from html_blocks import blocks
import pytest

from results_board_rows import enrich_existing_boards, regions, visible_ranges, LINE_MODELS, reconcile_summary
import results_roi
from tests.test_results_roi import database, add_game


def tile(label, record="1-0"):
    return (f'<div class="daily-tally-card"><div class="daily-model">{label}</div>'
            f'<div class="daily-acc">100%</div><div class="daily-rec">{record}</div></div>')


def page(day):
    start = (datetime.fromisoformat(day) - timedelta(days=6)).date().isoformat()
    models = "".join(tile(name) for name in ("Grinder2", "Takedown", "Edge", "XSharp", "Market Consensus", "Efficiency"))
    markets = '<div style="display:grid;grid-template-columns:1fr 1fr">' + tile("Prediction Lab Spread") + tile("XSharp Over/Under") + "</div>"
    return (
        '<html><main><div class="daily-tally"><h2>Last Night Results — ' + day + '</h2>'
        '<div class="daily-tally-grid">' + models + '</div>' + markets + '</div>'
        '<div class="daily-tally"><h2>Last 7 Days Results — ' + start + ' to ' + day + '</h2>'
        '<div class="daily-tally-grid">' + models + '</div>' + markets + '</div>'
        '<div class="season-original"><h2>Season Performance</h2>'
        '<div class="roi-grid">Original season headline</div>' + markets + '</div>'
        '<div class="model-grid">' + models + '</div>'
        '<div id="original-final-cards">Untouched final scores and cards</div>'
        '<script>const untouched="<div class=\\"daily-tally\\">not a real board</div>";</script>'
        '</main></html>'
    )


def assert_all_markets(html):
    found = regions(html)
    assert {"Last Night", "Last 7 Days", "Season"} <= {window for _, window, *_ in found}
    for region, window, _, markets in found:
        if not markets:
            continue
        part = html[region.start:region.end]
        for _, _, label in LINE_MODELS:
            assert part.count(f'<div class="daily-model">{label}</div>') == 1
        assert 'data-recorded-roi="1"' in part


def test_existing_board_gains_only_missing_market_slots_and_correct_roi(database):
    day = (datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)).isoformat()
    add_game(database, day=day)
    data = results_roi.report(database, "NCAAW")
    original_data = deepcopy(data)
    html = page(day)
    fixed = enrich_existing_boards(html, "NCAAW", data)
    assert_all_markets(fixed)
    assert "ROI +83.33%" in fixed
    assert "ROI -100.00%" in fixed
    assert "ROI +50.00%" in fixed
    assert 'id="published-results-roi"' not in fixed
    assert "Model Results &amp; ROI" not in fixed
    assert '<div id="original-final-cards">Untouched final scores and cards</div>' in fixed
    assert '<script>const untouched="<div class=\\"daily-tally\\">not a real board</div>";</script>' in fixed
    assert data == original_data
    assert enrich_existing_boards(fixed, "NCAAW", data) == fixed


def test_missing_prices_explain_na_without_inventing_returns(database):
    day = (datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)).isoformat()
    add_game(database, day=day, snapshot={"book_spread": -5, "book_total": 205, "ensemble_prob": 60})
    data = results_roi.report(database, "NCAAW")
    fixed = enrich_existing_boards(page(day), "NCAAW", data)
    assert_all_markets(fixed)
    assert "ROI N/A" in fixed
    assert "no verified price" in fixed
    assert "ROI +100" not in fixed


def test_actual_augmentation_enriches_existing_board_not_appended_report(database):
    day = (datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)).isoformat()
    add_game(database, sport="NCAAB", day=day)
    fixed = results_roi.augment(page(day), "NCAAB", database)
    assert_all_markets(fixed)
    assert "ROI +83.33%" in fixed
    assert 'id="published-results-roi"' not in fixed


def test_recovered_nfl_structure_stays_single_and_scores_stay_untouched(database):
    root = Path(__file__).resolve().parents[1]
    capture = root / ".cache/recovery_live_classic_nfl.html"
    if not capture.is_file():
        pytest.skip("Local NFL response capture unavailable")
    html = capture.read_text()
    add_game(database, sport="NFL")
    fixed = enrich_existing_boards(html, "NFL", results_roi.report(database, "NFL"))
    assert_all_markets(fixed)
    assert fixed.count('id="pl-consensus-records"') == html.count('id="pl-consensus-records"') == 1
    assert fixed.count('id="pl-books-pl-records"') == html.count('id="pl-books-pl-records"') == 1


def test_dated_results_use_the_visible_period_not_whatever_day_the_server_runs():
    day = date(2026, 11, 30)
    ranges = visible_ranges(page(day.isoformat()), date(2026, 12, 15),
                            (date(2026, 11, 1), date(2026, 12, 15)))
    assert ranges["Last Night"] == (day, day)
    assert ranges["Last 7 Days"] == (date(2026, 11, 24), day)


def test_recent_tables_keep_their_structure_and_get_independent_market_returns(database):
    day = (datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)).isoformat()
    add_game(database, day=day)
    table = lambda name, labels: (
        f'<h4 class="picks-recent-mkt">{name}</h4><table><tbody>'
        + "".join(f"<tr><th>{label}</th><td>—</td></tr>" for label in labels)
        + "</tbody></table>"
    )
    html = "".join(
        '<div class="picks-recent-col"><h3>' + title + "</h3>"
        + table("Moneyline", ["Efficiency", "XSharp"])
        + table("Spread", ["Prediction Lab", "XSharp"])
        + table("Totals", ["Prediction Lab", "XSharp"]) + "</div>"
        for title in (f"Last Night — {day}", "Last 7 days", "Last 30 days")
    )
    ranges = visible_ranges(html, date.fromisoformat(day) + timedelta(days=1),
                            (date.fromisoformat(day) - timedelta(days=100), date.fromisoformat(day)))
    assert ranges["Last 30 Days"] == (date.fromisoformat(day) - timedelta(days=29), date.fromisoformat(day))
    data = results_roi.report(database, "NCAAW", ranges=ranges)
    fixed = enrich_existing_boards(html, "NCAAW", data)
    assert fixed.count("<table>") == html.count("<table>") == 9
    assert fixed.count('data-recorded-roi="1"') == 18
    assert "ROI +83.33%" in fixed and "ROI -100.00%" in fixed
    assert enrich_existing_boards(fixed, "NCAAW", data) == fixed


def test_nhl_season_includes_the_actual_september_opener(monkeypatch):
    monkeypatch.setitem(sys.modules, "NHL77FINAL", SimpleNamespace(
        _SEASON_WINDOWS={"NHL": ((10, 1), (6, 30))}))
    assert results_roi._board_season("NHL", date(2026, 9, 30)) == (
        date(2026, 9, 29), date(2026, 9, 30))


def test_original_flat_unit_summary_cannot_keep_a_conflicting_old_return(database):
    capture = Path(__file__).resolve().parents[1] / ".cache/recovery_live_classic_ncaaw.html"
    if not capture.is_file():
        pytest.skip("Local NCAAW response capture unavailable")
    html = capture.read_text()
    position = html.index("Flat Unit Tracking")
    containers = [item for item in blocks(html, lambda tag, attrs: tag == "div")
                  if item.start < position < item.end]
    item = min(containers, key=lambda node: node.end - node.start)
    summary = html[item.start:item.end]
    add_game(database)
    fixed = reconcile_summary(summary, results_roi.report(database, "NCAAW", date(2026, 12, 15)))
    assert "+50.00%" in fixed
    assert "+100.00%" not in fixed
    assert "Model: 7 Days Market Consensus · Season Grinder2" in fixed
    assert fixed.count('class="roi-grid"') == 1
    assert "Percentages are <strong>win rate" not in fixed
    assert reconcile_summary(fixed, results_roi.report(database, "NCAAW", date(2026, 12, 15))) == fixed


def test_soccer_league_roi_never_uses_another_leagues_games(database):
    add_game(database, sport="SOCCER", gid="one")
    add_game(database, sport="SOCCER", gid="two")
    with sqlite3.connect(database) as conn:
        conn.execute("ALTER TABLE predictions ADD COLUMN league")
        conn.execute("ALTER TABLE games ADD COLUMN league")
        for table in ("predictions", "games"):
            conn.execute(f"UPDATE {table} SET league=? WHERE game_id='one'", ("English Premier League",))
            conn.execute(f"UPDATE {table} SET league=? WHERE game_id='two'", ("German Bundesliga",))
    rows = results_roi.report(database, "SOCCER", date(2026, 12, 15), leagues=("eng.1",))
    assert rows["Season"][("Moneyline", "Market Consensus")]["graded"] == 1
