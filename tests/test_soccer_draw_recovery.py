from copy import deepcopy
import ast
import gzip
import json
import re
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

from flask import Flask
import pytest

ROOT = Path(__file__).resolve().parents[1]


def saved_cards():
    path = ROOT / ".cache/web_cards/soccer-picks.member.v2.json.gz"
    if not path.is_file():
        pytest.skip("Local customer soccer cards unavailable")
    return json.loads(gzip.decompress(path.read_bytes()))


@pytest.mark.parametrize("query", ["?limit=50", "", "?limit=50&cached=1"])
def test_actual_soccer_cards_keep_visible_draw_labels_on_every_api_path(monkeypatch, query):
    import web_api
    original = saved_cards()
    before = deepcopy(original)
    monkeypatch.setitem(sys.modules, "NHL77FINAL", SimpleNamespace(
        DATABASE="not-used", _SEO_SLUG_TO_SPORT={"soccer-picks": "SOCCER"}))
    monkeypatch.setitem(sys.modules, "auth_system", SimpleNamespace(is_premium_user=lambda: True))
    monkeypatch.setitem(sys.modules, "flask_login", SimpleNamespace(
        current_user=SimpleNamespace(is_authenticated=True)))
    monkeypatch.setitem(sys.modules, "market_card_refresh", SimpleNamespace(
        refresh=lambda data, *args, **kwargs: data))
    monkeypatch.setattr(web_api, "_cards_for_tier", lambda *args: (time.time(), original))
    monkeypatch.setattr(web_api, "_saved_cards", lambda *args: None)
    monkeypatch.setattr(web_api, "_start_full_cards", Mock())
    monkeypatch.setattr(web_api, "_save_cards", Mock())
    monkeypatch.setattr(web_api, "_sport_in_season_for_cards", lambda *args: False)
    monkeypatch.setattr(web_api, "_ensure_live_share_image", lambda data, *args: data)
    monkeypatch.setattr(web_api, "_restamp_consensus_hist_on_payload", lambda data, *args: data)
    monkeypatch.setattr(web_api, "_kalshi_payload_for_viewer", lambda data, *args, **kwargs: data)
    app = Flask("soccer-draw-recovery")
    app.testing = True
    app.register_blueprint(web_api.api)
    response = app.test_client().get("/api/web/sports/soccer-picks/cards" + query)
    assert response.status_code == 200
    cards = response.get_json()["cards"]
    qualified = 0
    for card in cards:
        match = web_api._PL_PROJ_RE.search(card["html"])
        if match and web_api._level_projected_score(match[1]):
            qualified += 1
            assert 'data-soccer-draw-pick="1"' in card["html"]
            assert 'class="pl-v2-draw-note"' in card["html"]
            assert ">Draw</span>" in card["html"]
    assert qualified > 0
    assert original == before


@pytest.mark.parametrize("path", ["/soccer-picks", "/classic/soccer-picks"])
def test_classic_saved_cards_get_the_same_draw_label_without_changing_projections(path):
    import re
    import web_api
    from soccer_draw_labels import install
    from model_disclosure_privacy import install as install_privacy

    cards = saved_cards()["cards"]
    original = "<html><main>" + "".join(card["html"] for card in cards) + "</main></html>"
    app = Flask("soccer-classic-draws")
    app.testing = True
    app.add_url_rule(path, view_func=lambda: original)
    @app.after_request
    def existing_page_repair(response):
        response.set_data(original)
        return response
    install_privacy(app)
    install(app)
    response = app.test_client().get(path)
    fixed = response.get_data(as_text=True)
    assert response.status_code == 200
    expected = sum(bool((m := web_api._PL_PROJ_RE.search(card["html"]))
                        and web_api._level_projected_score(m[1])) for card in cards)
    assert expected > 0
    assert fixed.count('data-soccer-draw-pick="1"') == expected
    assert fixed.count('class="pl-v2-draw-note"') == expected
    assert web_api._PL_PROJ_RE.findall(fixed) == web_api._PL_PROJ_RE.findall(original)
    assert re.findall(r'data-game-id="([^"]+)"', fixed) == re.findall(r'data-game-id="([^"]+)"', original)


def test_draw_label_hook_is_registered_before_the_real_server_entrypoint():
    tree = ast.parse((ROOT / "NHL77FINAL.py").read_text())
    calls = [node for node in tree.body if isinstance(node, ast.Expr)
             and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
             and node.value.func.id == "_install_soccer_draw_labels"]
    assert len(calls) == 1
    assert isinstance(calls[0].value.args[0], ast.Name) and calls[0].value.args[0].id == "app"


def test_real_soccer_draw_survives_public_card_conversion_without_private_fields():
    import web_api
    from paywall import free_card

    checked = 0
    for card in saved_cards()["cards"]:
        match = web_api._PL_PROJ_RE.search(card["html"])
        if not match or not web_api._level_projected_score(match[1]):
            continue
        public = free_card(card["html"], card)["html"]
        assert 'data-soccer-draw-pick="1"' in public
        assert ">Draw</span>" in public
        assert "proj-val" not in public
        assert "odds-pricing-table" not in public
        checked += 1
    assert checked > 0


def test_actual_already_public_classic_page_recovers_labels_from_same_published_cards(monkeypatch):
    import web_api
    from soccer_draw_labels import install

    path = ROOT / ".cache/recovery_live_classic_soccer.html"
    if not path.is_file():
        pytest.skip("Local classic response capture unavailable")
    original = path.read_text()
    published = saved_cards()
    monkeypatch.setattr(web_api, "_saved_cards", lambda slug, tier: (time.time(), published))
    app = Flask("soccer-public-capture")
    app.testing = True
    app.add_url_rule("/classic/soccer-picks", view_func=lambda: original)
    install(app)
    fixed = app.test_client().get("/classic/soccer-picks").get_data(as_text=True)
    qualified = sum(bool((m := web_api._PL_PROJ_RE.search(c["html"]))
                         and web_api._level_projected_score(m[1])) for c in published["cards"])
    assert qualified > 0
    assert fixed.count(">Draw</span>") == qualified
    assert not re.search(r'<span[^>]*class="proj-val"', fixed)
    assert not re.search(r'<table[^>]*class="odds-pricing-table"', fixed)
