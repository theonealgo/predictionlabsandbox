"""Full college scoreboards and posted prices, without model estimates."""
from datetime import datetime, timedelta
import math
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def full_scoreboard_url(url):
    parts = urlsplit(url)
    if parts.hostname not in ("site.api.espn.com", "site.web.api.espn.com"):
        return url
    if not parts.path.endswith("/scoreboard") or not any(
        f"/{league}/" in parts.path
        for league in ("mens-college-basketball", "womens-college-basketball")
    ):
        return url
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    params["groups"] = "50"
    try:
        params["limit"] = str(max(1000, int(params.get("limit", 0))))
    except (TypeError, ValueError):
        params["limit"] = "1000"
    return urlunsplit(parts._replace(query=urlencode(params)))


def expand_capped_scoreboard(url, payload, fetch):
    """Split a capped college range into days instead of silently losing games."""
    url = full_scoreboard_url(url)
    parts = urlsplit(url)
    if not any(f"/{league}/" in parts.path for league in
               ("mens-college-basketball", "womens-college-basketball")):
        return payload
    params = dict(parse_qsl(parts.query))
    events = payload.get("events") or []
    dates = params.get("dates", "").split("-")
    if len(dates) != 2 or len(events) < int(params.get("limit", 1000)):
        return payload
    try:
        start, end = (datetime.strptime(day, "%Y%m%d") for day in dates)
    except ValueError:
        return payload
    if not 0 <= (end - start).days <= 31:
        return payload
    by_id = {str(e["id"]): e for e in events if e.get("id")}
    for offset in range((end - start).days + 1):
        daily = dict(params, dates=(start + timedelta(days=offset)).strftime("%Y%m%d"))
        try:
            data = fetch(urlunsplit(parts._replace(query=urlencode(daily))))
            for event in data.get("events") or []:
                if event.get("id"):
                    by_id[str(event["id"])] = event
        except Exception:
            # Retain the available range data if an individual day is unavailable.
            continue
    return dict(payload, events=list(by_id.values()))


def _number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def without_legacy_estimates(row):
    """Old untagged spread estimates must be reverified, not shown as book ML."""
    if str(row.get("source") or "") != "pl_book_odds_api":
        return row
    prices = (_number(row.get("home_moneyline")), _number(row.get("away_moneyline")))
    if prices in ((-9900.0, 1814.0), (1814.0, -9900.0)):
        return dict(row, home_moneyline=None, away_moneyline=None)
    return row


def posted_odds(competition):
    """Read only prices actually supplied by ESPN; never imply ML from spread."""
    def mapping(value):
        return value if isinstance(value, dict) else {}

    if not isinstance(competition, dict):
        return {}
    items = competition.get("odds") or []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return {}
    items = [item for item in items if isinstance(item, dict)
             and "live" not in str(mapping(item.get("provider")).get("name", "")).lower()]
    items.sort(key=lambda item: "draftkings" not in
               str(mapping(item.get("provider")).get("name", "")).lower())
    records = []
    for item in items:
        result = {}
        for key, raw in (("book_spread", item.get("spread")), ("book_total", item.get("overUnder"))):
            value = _number(raw)
            if value is not None:
                result[key] = value
        for side in ("home", "away"):
            team = mapping(item.get(side + "TeamOdds"))
            value = _number(team.get("moneyLine"))
            widget = mapping(mapping(item.get("moneyline")).get(side))
            if value is None:
                value = _number(mapping(widget.get("close") or widget.get("current")).get("odds"))
            if value is not None and abs(value) >= 100:
                result["book_" + side + "_moneyline"] = int(round(value))
        def current(group, side):
            widget = mapping(mapping(item.get(group)).get(side))
            return mapping(widget.get("close") or widget.get("current"))

        def american(raw):
            value = _number(raw)
            return int(round(value)) if value is not None and abs(value) >= 100 else None

        spread_sides = {side: current("pointSpread", side) for side in ("home", "away")}
        home_line = _number(spread_sides["home"].get("line"))
        away_line = _number(spread_sides["away"].get("line"))
        if home_line is not None:
            result["book_spread"] = home_line
        elif away_line is not None:
            result["book_spread"] = -away_line
        for side in ("home", "away"):
            quote = spread_sides[side]
            line = _number(quote.get("line"))
            expected = result.get("book_spread")
            if expected is not None and side == "away":
                expected = -expected
            if line is not None and expected != line:
                continue
            raw = quote.get("odds") if quote else mapping(item.get(side + "TeamOdds")).get("spreadOdds")
            value = american(raw)
            if value is not None and result.get("book_spread") is not None:
                result["spread_price_" + side] = value

        total_sides = {side: current("total", side) for side in ("over", "under")}
        lines = {side: _number(str(quote.get("line") or "").lstrip("oOuU").strip())
                 for side, quote in total_sides.items()}
        explicit = lines["over"] if lines["over"] is not None else lines["under"]
        if explicit is not None:
            result["book_total"] = explicit
        for side in ("over", "under"):
            quote = total_sides[side]
            if lines[side] is not None and lines[side] != result.get("book_total"):
                continue
            value = american(quote.get("odds") if quote else item.get(side + "Odds"))
            if value is not None and result.get("book_total") is not None:
                result["total_" + side + "_price"] = value
        if result:
            result["book_odds_source"] = "ESPN Scoreboard: " + str(
                mapping(item.get("provider")).get("name") or "sportsbook")
            records.append(result)
    if not records:
        return {}
    result = dict(records[0])
    for other in records[1:]:
        used = False
        if not all(key in result for key in ("book_home_moneyline", "book_away_moneyline")):
            if all(key in other for key in ("book_home_moneyline", "book_away_moneyline")):
                for key in ("book_home_moneyline", "book_away_moneyline"):
                    result[key] = other[key]
                result["book_moneyline_source"] = other["book_odds_source"]
                used = True
        for line, fields in (
            ("book_spread", ("spread_price_home", "spread_price_away")),
            ("book_total", ("total_over_price", "total_under_price")),
        ):
            if line not in result and line in other:
                result[line] = other[line]
                used = True
            if other.get(line) != result.get(line):
                continue
            for field in fields:
                if field not in result and field in other:
                    result[field] = other[field]
                    used = True
        if used and other["book_odds_source"] not in result["book_odds_source"]:
            result["book_odds_source"] += " / " + other["book_odds_source"]
    return result
