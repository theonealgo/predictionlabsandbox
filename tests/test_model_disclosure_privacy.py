from flask import Flask

from model_disclosure_privacy import strip_model_disclosures, install


def soccer_expected_goals():
    return (
        '<div class="sf-item"><span class="sf-label">PL Expected Goals</span>'
        '<span class="sf-val">3.57 · Home 1.88 · Away 1.69</span>'
        '<button class="pl-info-btn" data-tip="Prediction Lab expected goals from each club’s recent form '
        '(home and away), not a head-to-head last-10 average.">ⓘ</button></div>'
        '<button class="pl-info-btn" title="N/A: no prior matches for one team.">ⓘ</button>'
    )


def test_expected_goals_methodology_removed_but_score_and_unavailability_preserved():
    html = strip_model_disclosures(soccer_expected_goals())
    assert 'recent form' not in html
    assert '3.57 · Home 1.88 · Away 1.69' in html
    assert 'N/A: no prior matches for one team.' in html


def test_actual_cached_soccer_cards_api_strips_methodology(monkeypatch):
    import gzip
    import json
    from pathlib import Path
    import sys
    import tempfile
    from types import SimpleNamespace
    import web_api
    from site_words import WORDING_VERSION
    monkeypatch.setitem(sys.modules, 'auth_system', SimpleNamespace(is_premium_user=lambda: True))
    monkeypatch.setitem(sys.modules, 'flask_login',
                        SimpleNamespace(current_user=SimpleNamespace(is_authenticated=True)))
    monkeypatch.setitem(sys.modules, 'NHL77FINAL',
                        SimpleNamespace(_SEO_SLUG_TO_SPORT={'soccer-picks': 'SOCCER'}))
    monkeypatch.setattr(web_api, '_CARDS', {})
    monkeypatch.setattr(web_api, '_kalshi_payload_for_viewer', lambda payload, *args, **kwargs: payload)
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        monkeypatch.setattr(web_api, '_CARDS_DIR', Path(folder))
        payload = {'cards': [{'html': '<div class="pl-pick-v2">' + soccer_expected_goals() + '</div>'}],
                   'total': 1, 'words': WORDING_VERSION}
        (Path(folder) / 'soccer-picks.member.v2.json.gz').write_bytes(
            gzip.compress(json.dumps(payload).encode()))
        app = Flask('soccer-cached-disclosure-test')
        app.testing = True
        app.register_blueprint(web_api.api)
        response = app.test_client().get('/api/web/sports/soccer-picks/cards?cached=1&limit=10')
        assert response.status_code == 200
        html = response.get_json()['cards'][0]['html']
        assert 'recent form' not in html
        assert '3.57 · Home 1.88 · Away 1.69' in html
        assert 'N/A: no prior matches for one team.' in html


def sample():
    return (
        '<div class="pl-soccer-model-taxonomy" data-pl-soccer-model-taxonomy="1">Private blend details</div>'
        '<div class="pc-name" title="private formula">Efficiency</div>'
        '<button class="pl-info-btn" data-tip="Strategy based on our spread lean">ⓘ</button>'
        '<div class="pc-val">67.2%</div><div class="pc-side home">Home</div>'
        '<div class="line-chip-label">Historical record</div>'
        '<button class="pl-info-btn" title="10 wins from 15 games">ⓘ</button>'
        '<div class="pc-val" title="No pregame forecast was saved">N/A</div>'
    )


def test_removes_controls_and_ip_from_html_not_just_css():
    html = strip_model_disclosures(sample())
    for private in ("Private blend details", "private formula", "Strategy based on", "pl-soccer-model-taxonomy"):
        assert private not in html
    for preserved in ("Efficiency", "67.2%", "pc-side home", "10 wins from 15 games", "No pregame forecast was saved"):
        assert preserved in html
    assert strip_model_disclosures(html) == html


def test_nested_model_control_removed_but_score_unchanged():
    html = '<div class="pc-name">XSharp<button class="pl-info-btn" title="expected goal rates">i</button></div><div>80–70</div>'
    assert strip_model_disclosures(html) == '<div class="pc-name">XSharp</div><div>80–70</div>'


def test_final_html_pass_strips_reinjected_controls_but_not_dogs():
    app = Flask("model-disclosure-local")
    install(app)
    @app.after_request
    def late_injector(response):
        response.set_data(sample())
        return response
    app.add_url_rule("/soccer-picks", endpoint="soccer", view_func=lambda: "page")
    app.add_url_rule("/dogs-picks", endpoint="dogs", view_func=lambda: "page")
    with app.test_client() as client:
        assert b"Strategy based on" not in client.get("/soccer-picks").data
        assert b"Strategy based on" in client.get("/dogs-picks").data
