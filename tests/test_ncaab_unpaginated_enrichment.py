import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from flask import Flask, jsonify, request


class NcaabUnpaginatedEnrichmentTests(unittest.TestCase):
    def response_for(self, sport):
        root = Path(__file__).resolve().parents[1]
        tree = ast.parse((root / "web_api.py").read_text())
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "api_cards")
        node.decorator_list = []
        card = {"html": "original", "date": "2026-12-15"}
        payload = {"cards": [card], "suppressed_stale_predictions": False}
        market = Mock(return_value=[dict(card, html="market repaired")])
        h2h = Mock()
        env = {
            "request": request,
            "jsonify": jsonify,
            "current_app": SimpleNamespace(_get_current_object=lambda: None),
            "time": SimpleNamespace(time=lambda: 100),
            "_CARDS_KEEP": 1000,
            "_CARDS_BUILDING": set(),
            "_sport_for": lambda slug: sport,
            "_cards_for_tier": lambda *args: (99, payload),
            "_college_feed_needs_upgrade": lambda *args: False,
            "_ensure_live_share_image": lambda data, slug: data,
            "_restamp_consensus_hist_on_payload": lambda data, sport: data,
            "_kalshi_payload_for_viewer": lambda data, *args, **kwargs: data,
            "_lock_cards_for_viewer": lambda data, *args: data,
            "_stamp_college_market_odds": market,
            "_stamp_soccer_level_draw": lambda card: card,
        }
        exec(compile(ast.Module(body=[node], type_ignores=[]), "web_api.py", "exec"), env)
        modules = {
            "auth_system": SimpleNamespace(is_premium_user=lambda: True),
            "flask_login": SimpleNamespace(current_user=SimpleNamespace(is_authenticated=True)),
            "NHL77FINAL": SimpleNamespace(DATABASE="unused"),
            "slate_freshness": SimpleNamespace(current_payload=lambda data: data),
            "market_card_refresh": SimpleNamespace(refresh=lambda data, *args, **kwargs: data),
            "h2h_last3": SimpleNamespace(stamp_card_list=h2h),
        }
        app = Flask(__name__)
        with app.test_request_context("/api/web/sports/ncaab-picks/cards"):
            with patch.dict("sys.modules", modules):
                result = env["api_cards"]("ncaab-picks").get_json()
        return result, market, h2h, payload

    def test_ncaab_no_limit_applies_market_and_h2h_repairs(self):
        result, market, h2h, original = self.response_for("NCAAB")
        market.assert_called_once_with(original["cards"], "NCAAB")
        h2h.assert_called_once()
        self.assertEqual(result["cards"][0]["html"], "market repaired")
        self.assertEqual(original["cards"][0]["html"], "original")

    def test_other_sports_are_unchanged(self):
        for sport in ("NCAAW", "NBA", "NFL", "SOCCER"):
            with self.subTest(sport=sport):
                result, market, h2h, original = self.response_for(sport)
                market.assert_not_called()
                h2h.assert_not_called()
                self.assertEqual(result["cards"], original["cards"])


if __name__ == "__main__":
    unittest.main()
