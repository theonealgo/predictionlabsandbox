import unittest
import sqlite3
from unittest.mock import patch

from college_market_odds import (
    apply_market_odds,
    load_lines,
    kalshi_moneylines,
    match_kalshi_games,
    payout_to_american,
    price_to_american,
    label_kalshi_moneylines,
    stamp_cards,
    _names_match,
    _real_book_row,
)


def _card(game_id="NCAAB_401922235", away="Queens University Royals", home="Sacred Heart Pioneers"):
    html = f'''<article data-game-id="{game_id}">
<div class="ml-line face-books-ml">
                <span class="ml-src books">Market Odds</span>
                <span class="ml-num ">N/A</span><button type="button" class="h2h-info-btn" title="none">i</button>
            </div>
<div class="ml-line face-pl-ml"><span class="ml-src pl">PredictionLab</span><span class="ml-num fav">-139</span></div>
<div class="ml-line face-books-ml">
                <span class="ml-src books">Market Odds</span>
                <span class="ml-num ">N/A</span><button type="button" class="h2h-info-btn" title="none">i</button>
            </div>
<td class="market-k">Spread</td>
                    <td class="val-books">N/A <button type="button" class="h2h-info-btn" title="none">i</button></td>
                    <td class="val-pl">Queens University Royals -6.5</td>
<td class="market-k">Total</td>
                    <td class="val-books">N/A <button type="button" class="h2h-info-btn" title="none">i</button></td>
<div class="model-box">Grinder2</div><div class="model-val">N/A</div>
</article>'''
    return {"html": html, "away": away, "home": home, "date": "2026-12-14"}


class MarketOddsTests(unittest.TestCase):
    def test_visitor_path_never_fetches_kalshi_over_network(self):
        with patch("college_market_odds.kalshi_quotes_for", side_effect=AssertionError("HTTP on visitor thread")):
            result = apply_market_odds([_card()], "NCAAB", None, network=False)
        self.assertEqual(result[0]["html"], _card()["html"])

    def test_displayed_payout_and_actual_price_are_distinct(self):
        self.assertEqual(payout_to_american(1.38), -263)
        self.assertEqual(payout_to_american(3.18), 218)
        self.assertEqual(price_to_american("0.70"), -233)
        self.assertEqual(price_to_american("0.30"), 233)
        for multiplier, expected in ((93.5, 9250), (1.90, -111), (1.93, -108),
                                     (4.51, 351), (1.22, -455), (31.2, 3020),
                                     (1.02, -5000), (2.29, 129), (1.65, -154)):
            self.assertEqual(payout_to_american(multiplier), expected)

    def test_actual_yes_ask_not_midpoint_is_converted(self):
        self.assertEqual(kalshi_moneylines(
            {"bid": "0.68", "ask": "0.70"}, {"bid": "0.28", "ask": "0.30"},
        ), (-233, 233))

    def test_both_sides_negative_can_be_real_quotes(self):
        self.assertEqual(kalshi_moneylines(
            {"bid": "0.51", "ask": "0.5263"}, {"bid": "0.50", "ask": "0.5181"},
        ), (-101, 101))

    def test_nonfinite_quotes_and_payouts_are_rejected(self):
        for value in ("nan", "inf", "-inf", None, ""):
            self.assertIsNone(payout_to_american(value))
            self.assertIsNone(price_to_american(value))
            self.assertIsNone(kalshi_moneylines(
                {"bid": value, "ask": "0.70"}, {"bid": "0.28", "ask": "0.30"},
            ))

    def test_kalshi_backup_is_visibly_distinguished_from_sportsbook(self):
        card = _card()
        quotes = {("2026-12-14", card["away"], card["home"]): {
            "away": {"bid": "0.68", "ask": "0.70"},
            "home": {"bid": "0.28", "ask": "0.30"},
        }}
        result = stamp_cards([card], {}, quotes)[0]["html"]
        self.assertIn("Includes Kalshi", result)
        self.assertIn("before fees", result)
        self.assertIn("not a sportsbook quote", result)
        self.assertEqual(label_kalshi_moneylines(result), result)
        self.assertNotIn("Includes Kalshi", card["html"])

    def test_existing_numeric_market_cells_are_never_replaced(self):
        card = _card()
        card["html"] = card["html"].replace('class="val-books">N/A', 'class="val-books">-120')
        line = {"home_moneyline": 156, "away_moneyline": -189, "spread": 4.5, "total": 167.5, "source": "ESPN Core API"}
        painted = stamp_cards([card], {"NCAAB_401922235": line})[0]["html"]
        self.assertEqual(painted.count('class="val-books">-120'), 2)

    def test_spread_total_do_not_require_moneylines(self):
        line = {"spread": -12.5, "total": 141.5, "source": "ESPN Core API"}
        painted = stamp_cards([_card()], {"NCAAB_401922235": line})[0]["html"]
        self.assertIn("Sacred Heart Pioneers -12.5", painted)
        self.assertIn(">141.5<", painted)
        self.assertEqual(painted.count('<span class="ml-num ">N/A</span>'), 2)
        self.assertIn('class="model-val">N/A', painted)

    def test_existing_moneylines_do_not_block_spread_total(self):
        card = _card()
        card["html"] = card["html"].replace('class="ml-num ">N/A', 'class="ml-num fav">-120')
        line = {"spread": 4.5, "total": 167.5, "source": "ESPN Core API"}
        painted = stamp_cards([card], {"NCAAB_401922235": line})[0]["html"]
        self.assertEqual(painted.count('class="ml-num fav">-120'), 2)
        self.assertIn(">167.5<", painted)

    def test_only_home_blank_keeps_team_positions(self):
        card = _card()
        card["html"] = card["html"].replace('class="ml-num ">N/A', 'class="ml-num fav">-200', 1)
        line = {"away_moneyline": -189, "home_moneyline": 156, "source": "ESPN Core API"}
        painted = stamp_cards([card], {"NCAAB_401922235": line})[0]["html"]
        self.assertIn(">-200<", painted)
        self.assertIn(">+156<", painted)
        self.assertNotIn(">-189<", painted)

    def test_invalid_stored_prices_allow_kalshi_backup(self):
        card = _card()
        line = {"home_moneyline": -50000, "away_moneyline": 4000, "source": "ESPN Core API"}
        quote = {("2026-12-14", card["away"], card["home"]): {
            "away": {"bid": "0.70", "ask": "0.71"},
            "home": {"bid": "0.29", "ask": "0.30"},
        }}
        painted = stamp_cards([card], {"NCAAB_401922235": line}, quote)[0]["html"]
        self.assertNotIn('<span class="ml-num ">N/A', painted)
        self.assertNotIn("-50000", painted)

    def test_final_cards_unchanged(self):
        card = dict(_card(), isFinal=True)
        line = {"spread": -12.5, "total": 141.5, "source": "ESPN Core API"}
        self.assertEqual(stamp_cards([card], {"NCAAB_401922235": line})[0], card)

    def test_synthetic_espn_engine_is_not_market_data(self):
        for source in ("espn_engine", "ESPN model fallback", "", None):
            self.assertFalse(_real_book_row({"source": source}))

    def test_newer_synthetic_row_does_not_hide_real_odds(self):
        with sqlite3.connect(":memory:") as conn:
            conn.execute("CREATE TABLE betting_lines (game_id, sport, spread, total, home_moneyline, away_moneyline, source, fetched_at)")
            conn.executemany("INSERT INTO betting_lines VALUES (?,?,?,?,?,?,?,?)", [
                ("1", "NCAAW", -4.5, 140.5, -180, 150, "ESPN Core API", "2026-12-15 09:00"),
                ("1", "NCAAW", -3.5, 130.5, -160, 130, "espn_engine", "2026-12-15 10:00"),
            ])
            self.assertEqual(load_lines(conn, "NCAAW", ["1"])["1"]["total"], 140.5)

    def test_apply_requests_backup_for_invalid_stored_moneylines(self):
        line = {"home_moneyline": -50000, "away_moneyline": 4000, "source": "ESPN Core API"}
        card = _card()
        with patch("college_market_odds.load_lines", return_value={"NCAAB_401922235": line}), \
             patch("college_market_odds.kalshi_quotes_for", return_value={}) as backup:
            apply_market_odds([card], "NCAAB", object())
        backup.assert_called_once_with("NCAAB", [card])

    def test_wrapped_na_cells_and_tooltips_are_replaced(self):
        card = _card()
        card["html"] = card["html"].replace('class="val-books">N/A', 'class="val-books"><span title="unavailable">N/A</span>')
        card["html"] = card["html"].replace('class="h2h-info-btn"', 'class="pl-info-btn"')
        line = {"home_moneyline": 156, "away_moneyline": -189, "spread": 4.5, "total": 167.5, "source": "ESPN Core API"}
        painted = stamp_cards([card], {"NCAAB_401922235": line})[0]["html"]
        self.assertIn(">167.5<", painted)
        self.assertNotIn('class="pl-info-btn"', painted)

    def test_stored_espn_line_paints_market_odds(self):
        line = {
            "home_moneyline": 156, "away_moneyline": -189,
            "spread": 4.5, "total": 167.5,
            "source": "ESPN Core API (live fallback)",
        }
        painted = stamp_cards([_card()], {"NCAAB_401922235": line})[0]["html"]
        self.assertIn("Market Odds", painted)
        self.assertIn(">-189<", painted)
        self.assertIn(">+156<", painted)
        self.assertIn("Queens University Royals -4.5", painted)
        self.assertIn(">167.5<", painted)
        self.assertIn("PredictionLab", painted)
        self.assertIn(">-139<", painted)
        self.assertIn("Grinder2", painted)
        self.assertEqual(painted.count(">N/A<"), 1)

    def test_one_cent_market_is_rejected(self):
        self.assertIsNone(kalshi_moneylines(
            {"bid": "0.00", "ask": "0.01"},
            {"bid": "0.99", "ask": "1.00"},
        ))

    def test_two_sided_price_converts(self):
        self.assertEqual(payout_to_american(1.38), -263)
        self.assertEqual(payout_to_american(3.18), 218)
        away, home = kalshi_moneylines(
            {"bid": "0.70", "ask": "0.71"},
            {"bid": "0.29", "ask": "0.30"},
        )
        self.assertLess(away, 0)
        self.assertGreater(home, 0)

    def test_kalshi_does_not_replace_a_stored_line(self):
        line = {
            "home_moneyline": 156, "away_moneyline": -189,
            "spread": 4.5, "total": 167.5, "source": "ESPN Core API (live fallback)",
        }
        quotes = {("2026-12-14", "Queens University Royals", "Sacred Heart Pioneers"): {
            "away": {"bid": "0.70", "ask": "0.71"},
            "home": {"bid": "0.29", "ask": "0.30"},
        }}
        painted = stamp_cards([_card()], {"NCAAB_401922235": line}, quotes)[0]["html"]
        self.assertIn(">-189<", painted)
        self.assertNotIn(">-245<", painted)

    def test_names_do_not_cross_schools(self):
        self.assertTrue(_names_match("Queens University Royals", "Queens University"))
        self.assertFalse(_names_match("Northern Arizona Lumberjacks", "Northern Colorado"))
        self.assertFalse(_names_match("Arizona State Sun Devils", "Arizona Wildcats"))
        self.assertTrue(_names_match("South Carolina State Lady Bulldogs", "South Carolina St."))

    def test_one_cent_stored_line_stays_blank(self):
        line = {
            "home_moneyline": -50000, "away_moneyline": 4000,
            "spread": -26.5, "total": 124.5, "source": "pl_book_odds_api",
        }
        card = _card("NCAAW_1", "Bethune-Cookman Wildcats", "Florida Gators")
        painted = stamp_cards([card], {"NCAAW_1": line})[0]["html"]
        self.assertIn(">N/A<", painted)
        self.assertNotIn("-50000", painted)

    def test_espn_fallback_source_is_a_real_line(self):
        self.assertTrue(_real_book_row({"source": "ESPN Core API (live fallback)"}))

    def test_match_uses_the_game_date(self):
        markets = [
            {"event_ticker": "KXNCAAMBGAME-26DEC16UNCAQUC", "yes_sub_title": "Queens University",
             "yes_bid_dollars": "0.40", "yes_ask_dollars": "0.42"},
            {"event_ticker": "KXNCAAMBGAME-26DEC16UNCAQUC", "yes_sub_title": "UNC Asheville",
             "yes_bid_dollars": "0.58", "yes_ask_dollars": "0.60"},
            {"event_ticker": "KXNCAAMBGAME-26DEC14QUCSHU", "yes_sub_title": "Queens University",
             "yes_bid_dollars": "0.70", "yes_ask_dollars": "0.71"},
            {"event_ticker": "KXNCAAMBGAME-26DEC14QUCSHU", "yes_sub_title": "Sacred Heart",
             "yes_bid_dollars": "0.29", "yes_ask_dollars": "0.30"},
        ]
        found = match_kalshi_games([_card()], markets)
        quote = found[("2026-12-14", "Queens University Royals", "Sacred Heart Pioneers")]
        self.assertEqual(quote["away"]["bid"], "0.70")


if __name__ == "__main__":
    unittest.main()
