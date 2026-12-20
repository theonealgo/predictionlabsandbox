from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock

from flask import Flask
import pytest

import results_roi

BOARD = (
    '<html><main><table id="existing-results">'
    '<tr><th>Market favorite</th><td>1-0 (100%)</td><td>3-0 (100%)</td></tr>'
    '<tr><th>PL favorite</th><td>0-0</td><td>19-7 (73%)</td></tr></table>'
    '<button>Show last two days results cards</button>'
    '<div class="results-cards">Existing graded cards</div></main></html>'
)
OLD_PANEL = (
    '<section id="published-results-roi"><h2>Model Results &amp; ROI</h2>'
    '<h3>Last Night</h3><table><tr><td>N/A</td></tr></table>'
    '<p>No saved forecast and market line available to grade in this period.</p></section>'
)


@pytest.fixture
def database():
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        path = Path(folder) / 'results.sqlite'
        with sqlite3.connect(path) as conn:
            conn.execute('CREATE TABLE predictions(sport,game_id,game_date)')
            conn.execute('CREATE TABLE games(sport,game_id,game_date,home_score,away_score)')
        yield path


@pytest.mark.parametrize('sport', ['NCAAW', 'SOCCER', 'NCAAB', 'NFL'])
@pytest.mark.parametrize('prefix', ['', '/classic'])
@pytest.mark.parametrize('cached_panel', [False, True])
def test_classic_results_preserve_existing_board_without_appended_panel(
        monkeypatch, database, sport, prefix, cached_panel):
    app = Flask('results-panel-rollback')
    original = BOARD.replace('</main>', OLD_PANEL + '</main>') if cached_panel else BOARD
    app.add_url_rule(prefix + '/' + sport.lower() + '-results', view_func=lambda: original)
    results_roi.install(app, database)
    report = Mock(wraps=results_roi.report)
    monkeypatch.setattr(results_roi, 'report', report)
    response = app.test_client().get(prefix + '/' + sport.lower() + '-results')
    assert response.status_code == 200
    assert response.get_data(as_text=True) == BOARD
    report.assert_not_called()


@pytest.mark.parametrize('sport', ['NCAAW', 'SOCCER'])
@pytest.mark.parametrize('cached_panel', [False, True])
def test_real_results_api_preserves_existing_board_without_appended_panel(
        monkeypatch, database, sport, cached_panel):
    import web_api
    original = BOARD.replace('</main>', OLD_PANEL + '</main>') if cached_panel else BOARD
    monkeypatch.setitem(sys.modules, 'NHL77FINAL', SimpleNamespace(
        DATABASE=str(database), _SEO_SLUG_TO_SPORT={sport.lower() + '-picks': sport},
        _web_results_html=lambda selected: original))
    report = Mock(wraps=results_roi.report)
    monkeypatch.setattr(results_roi, 'report', report)
    app = Flask('results-api-panel-rollback')
    app.testing = True
    app.register_blueprint(web_api.api)
    response = app.test_client().get('/api/web/sports/' + sport.lower() + '-picks/results')
    assert response.status_code == 200
    assert response.get_json()['html'] == BOARD
    report.assert_not_called()
