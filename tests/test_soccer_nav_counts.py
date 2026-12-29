from soccer_nav_counts import counts
import unittest


class SoccerCountTests(unittest.TestCase):
    def test_distinct_days_duplicates_and_known_catalog(self):
        def card(identity, day, league):
            return {"date": day, "html": f'<div data-game-id="{identity}" data-league="{league}"></div>'}
        first = card("1", "2026-11-11", "English Premier League")
        result = counts({"cards": [first, first, card("2", "2026-11-12", "MLS"),
                                   card("3", "2026-11-13", "MLS"),
                                   card("4", "2026-11-12", "Unconfigured League")]}, "2026-11-11")
        self.assertEqual(result["today"], {"English Premier League": 1})
        self.assertEqual(result["tomorrow"], {"Major League Soccer": 1})
        self.assertTrue(result["available"])

    def test_no_cache_is_not_a_verified_zero(self):
        self.assertFalse(counts(None, "2026-11-11")["available"])
        self.assertTrue(counts({"cards": []}, "2026-11-11")["available"])
        self.assertEqual(counts({"cards": []}, "2026-11-11")["draws_today"], 0)

    def test_level_projected_score_counts_as_a_draw(self):
        def card(identity, score):
            html = (
                f'<div data-game-id="{identity}" data-league="English Premier League">'
                f'<span class="proj-model pl">Prediction Lab</span>'
                f'<span class="proj-val">{score}</span></div>'
            )
            return {"date": "2026-12-14", "html": html}
        result = counts({"cards": [
            card("level", "Tottenham 1 – Hull City 1"),
            card("halves", "Celta Vigo 1.5 – Espanyol 1.5"),
            card("split", "Bournemouth 2.5 – Arsenal 0.5"),
            card("winner", "Arsenal 2 – Chelsea 1"),
        ]}, "2026-12-14")
        self.assertEqual(result["today"], {"English Premier League": 4})
        self.assertEqual(result["draws_today"], 2)


if __name__ == "__main__":
    unittest.main()
