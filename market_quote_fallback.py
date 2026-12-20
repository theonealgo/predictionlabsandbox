"""Same-day market backup. Never creates predictions or retrospective prices."""
from datetime import datetime
from zoneinfo import ZoneInfo

TWO_WAY_SPORTS = {
    "NBA", "NFL", "NHL", "MLB", "NCAAB", "NCAAW", "NCAAF", "WNBA",
    "CFL", "TENNIS", "UFC",
}
QUOTE_SPORTS = TWO_WAY_SPORTS | {"SOCCER"}


def fill_same_day_moneylines(sport, predictions, fetch_quotes=None, today=None):
    """Fill missing ML from each team's actual YES contract, independently."""
    if sport not in QUOTE_SPORTS:
        # Golf outrights are not two-team matches.
        return []
    from college_market_odds import kalshi_quotes_for, kalshi_moneylines, _posted_ml_ok
    today = today or datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    candidates = []
    for pred in predictions or []:
        if not isinstance(pred, dict) or pred.get("home_score") is not None:
            continue
        if str(pred.get("game_date") or pred.get("date") or "")[:10] != today:
            continue
        if _posted_ml_ok(pred.get("book_away_moneyline"), pred.get("book_home_moneyline")):
            continue
        candidates.append({
            "date": today,
            "home": pred.get("home_team_id") or pred.get("home") or "",
            "away": pred.get("away_team_id") or pred.get("away") or "",
            "prediction": pred,
        })
    if not candidates:
        return []
    quotes = (fetch_quotes or kalshi_quotes_for)(sport, candidates)
    changed = []
    for card in candidates:
        quote = quotes.get((today, card["away"], card["home"]))
        if not quote:
            continue
        prices = kalshi_moneylines(quote.get("away") or {}, quote.get("home") or {})
        if not prices:
            continue
        pred = card["prediction"]
        for key, value in zip(("book_away_moneyline", "book_home_moneyline"), prices):
            if not _posted_ml_ok(pred.get(key), pred.get(key)):
                pred[key] = value
        pred["book_ml_estimated"] = False
        pred["book_odds_source"] = "ESPN / Kalshi prediction market (YES ask; before fees)"
        pred["book_moneyline_source"] = "Kalshi YES ask equivalent, before fees"
        changed.append(pred)
    return changed
