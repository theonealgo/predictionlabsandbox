"""Span counts dates that have a game, not empty calendar days."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from web_api import _upcoming_game_day_cards


def card(day, away="A", home="H", final=False):
    return {"date": day, "away": away, "home": home, "isFinal": final, "html": ""}


class GameDaySpanTests(unittest.TestCase):
    def test_span_zero_is_today_only(self):
        today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
        cards = _upcoming_game_day_cards([
            card(today, "Steelers", "Jaguars"),
            card("2026-12-17", "49ers", "Chargers"),
            card("2026-12-20", "Bills", "Browns"),
        ], 0)
        self.assertEqual([c["date"] for c in cards], [today])

    def test_empty_days_do_not_count(self):
        today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
        if today != "2026-12-14":
            self.skipTest("example is the Monday slate")
        cards = _upcoming_game_day_cards([
            card("2026-12-14", "Steelers", "Jaguars"),
            card("2026-12-17", "49ers", "Chargers"),
            card("2026-12-19", "Seahawks", "Eagles"),
            card("2026-12-19", "Bears", "Bills"),
            card("2026-12-20", "Home", "Away"),
            card("2026-12-13", "Old", "Game", final=True),
        ], 2)
        self.assertEqual(
            sorted({c["date"] for c in cards}),
            ["2026-12-14", "2026-12-17", "2026-12-19"],
        )

    def test_six_game_days_reaches_sunday(self):
        if datetime.now(ZoneInfo("America/New_York")).date().isoformat() != "2026-12-14":
            self.skipTest("example is the Monday slate")
        cards = _upcoming_game_day_cards([
            card("2026-12-14"),
            card("2026-12-17"),
            card("2026-12-19"),
            card("2026-12-20"),
        ], 6)
        self.assertEqual(
            sorted({c["date"] for c in cards}),
            ["2026-12-14", "2026-12-17", "2026-12-19", "2026-12-20"],
        )


if __name__ == "__main__":
    unittest.main()
