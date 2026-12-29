from espn_full_slate import posted_odds


def fixture():
    return {"odds": [{"provider": {"name": "DraftKings"}, "spread": 42.5, "overUnder": 136.5,
                     "pointSpread": {
                         "home": {"close": {"line": "-42.5", "odds": "-112"}},
                         "away": {"close": {"line": "+42.5", "odds": "-108"}},
                     },
                     "total": {
                         "over": {"close": {"line": "o136.5", "odds": "-108"}},
                         "under": {"close": {"line": "u136.5", "odds": "-112"}},
                     }}]}


def test_actual_widget_fields_preserve_handicap_and_all_four_prices():
    row = posted_odds(fixture())
    assert row["book_spread"] == -42.5
    assert row["spread_price_home"] == -112
    assert row["spread_price_away"] == -108
    assert row["total_over_price"] == -108
    assert row["total_under_price"] == -112
    assert "book_home_moneyline" not in row


def test_total_line_can_come_from_the_explicit_widget_without_a_flat_total():
    data = fixture()
    data["odds"][0].pop("overUnder")
    row = posted_odds(data)
    assert row["book_total"] == 136.5


def test_different_side_line_is_not_attached_to_the_selected_market():
    data = fixture()
    data["odds"][0]["pointSpread"]["away"]["close"]["line"] = "+41.5"
    data["odds"][0]["total"]["under"]["close"]["line"] = "u137.5"
    row = posted_odds(data)
    assert "spread_price_away" not in row
    assert "total_under_price" not in row


def test_old_flat_posted_prices_remain_supported_and_are_not_defaulted():
    row = posted_odds({"odds": [{"spread": -5, "overUnder": 200,
                                "homeTeamOdds": {"spreadOdds": -120},
                                "awayTeamOdds": {"spreadOdds": 105},
                                "overOdds": -115, "underOdds": -105}]})
    assert row["spread_price_home"] == -120
    assert row["spread_price_away"] == 105
    assert row["total_over_price"] == -115
    assert row["total_under_price"] == -105
    assert "spread_price_home" not in posted_odds({"odds": [{"spread": -5}]})


def test_available_second_provider_moneylines_are_checked_before_calling_odds_missing():
    data = fixture()
    data["odds"].append({"provider": {"name": "SecondBook"},
                         "homeTeamOdds": {"moneyLine": -180},
                         "awayTeamOdds": {"moneyLine": 155}})
    row = posted_odds(data)
    assert row["book_home_moneyline"] == -180 and row["book_away_moneyline"] == 155
    assert row["book_spread"] == -42.5
    assert "SecondBook" in row["book_moneyline_source"]


def test_second_provider_price_at_another_line_never_prices_the_first_line():
    data = fixture()
    data["odds"][0]["pointSpread"]["away"]["close"]["odds"] = "OFF"
    data["odds"].append({"provider": {"name": "SecondBook"}, "spread": -40.5,
                         "homeTeamOdds": {"spreadOdds": -120},
                         "awayTeamOdds": {"spreadOdds": 105}})
    row = posted_odds(data)
    assert row["book_spread"] == -42.5
    assert "spread_price_away" not in row
