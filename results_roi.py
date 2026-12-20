"""Customer results from saved forecasts/prices only. Never writes sports data."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from html import escape
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time as clock
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
MODELS = (
    ("Grinder2", "glicko2_prob", "glicko_home_prob"),
    ("Takedown", "trueskill_prob", "trueskill_home_prob"),
    ("Edge", "elo_prob", "elo_home_prob"),
    ("XSharp", "xgb_prob", "xgboost_home_prob"),
    ("Market Consensus", "ensemble_prob", "win_probability"),
    ("Efficiency", "efficiency_prob", None),
)
_CACHE = {}
_HTML_CACHE = {}
_LOCK = threading.Lock()


def _db_stamp(database):
    """Main file plus WAL. A score write must drop the cached report."""
    try:
        path = Path(database)
        st = path.stat()
        wal = Path(str(path) + "-wal")
        if wal.is_file():
            wst = wal.stat()
            return (st.st_mtime_ns, st.st_size, wst.st_mtime_ns, wst.st_size)
        return (st.st_mtime_ns, st.st_size, 0, 0)
    except Exception:
        return (0, 0, 0, 0)
SPORTS = {"NBA", "NHL", "NFL", "MLB", "NCAAB", "NCAAW", "NCAAF", "WNBA",
          "CFL", "SOCCER", "TENNIS", "UFC", "GOLF"}


def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


def price(value):
    value = number(value)
    return value if value is not None and abs(value) >= 100 else None


def entry():
    return dict(wins=0, losses=0, pushes=0, units_won=0.0, units_risked=0,
                graded=0, missing_odds=0, missing_inputs=0, roi_pct=None, reason=None)


def settle(bucket, result, odds):
    if result not in ("win", "loss", "push"):
        return
    bucket[{"win": "wins", "loss": "losses", "push": "pushes"}[result]] += 1
    bucket["graded"] += 1
    odds = price(odds)
    if odds is None:
        bucket["missing_odds"] += 1
        return
    bucket["units_risked"] += 1
    if result == "win":
        bucket["units_won"] += odds / 100 if odds > 0 else 100 / abs(odds)
    elif result == "loss":
        bucket["units_won"] -= 1


def finish(bucket):
    if bucket["units_risked"]:
        bucket["roi_pct"] = round(100 * bucket["units_won"] / bucket["units_risked"], 2)
    elif bucket["graded"]:
        bucket["reason"] = "Recorded prices are unavailable; these outcomes are excluded from monetary ROI."
    else:
        bucket["reason"] = "No saved forecast and market line available to grade in this period."
    return bucket


def _safe_source(source):
    source = str(source or "").lower()
    return not any(word in source for word in ("kalshi", "estimated", "synthetic", "model", "engine", "internal"))


def legacy_range(daily, start=None, end=None):
    """Price existing grades correctly without changing their model outcomes."""
    result = {key: entry() for key in ("moneyline", "spread", "total")}
    def day(value):
        return str(value.date() if isinstance(value, datetime) else value)[:10] if value else None
    start, end = day(start), day(end)
    for dated, bucket in (daily or {}).items():
        dated = str(dated)[:10]
        if (start and dated < start) or (end and dated > end):
            continue
        for game in bucket.get("games") or []:
            if game.get("skip_grading") or game.get("home_score") is None or game.get("away_score") is None:
                continue
            safe = _safe_source(game.get("book_odds_source")) and not game.get("book_ml_estimated")
            prob = number(game.get("ens_prob"))
            if prob is not None:
                prob = prob * 100 if 0 <= prob <= 1 else prob
                won = game.get("ens_correct")
                if won is None:
                    won = (prob >= 50) == (game["home_score"] > game["away_score"])
                    if game["home_score"] == game["away_score"]:
                        won = False
                odds = game.get("book_home_moneyline" if prob >= 50 else "book_away_moneyline")
                settle(result["moneyline"], "win" if won else "loss", odds if safe else None)
            for market, correct, pick in (
                ("spread", game.get("pl_spread_correct") if game.get("pl_spread_correct") is not None
                 else game.get("spread_correct"), game.get("pl_spread_pick") or game.get("spread_pick")),
                ("total", game.get("total_correct"), game.get("total_pick")),
            ):
                outcome = "push" if pick == "PUSH" else "win" if correct is True else "loss" if correct is False else None
                field = ("spread_price_home" if pick == "HOME" else "spread_price_away") if market == "spread" else (
                    "total_over_price" if pick == "OVER" else "total_under_price")
                settle(result[market], outcome, game.get(field) if safe and pick else None)
    return {key: finish(value) for key, value in result.items()}


def _snapshot(raw):
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def _stamp(raw):
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=ET)  # naive timestamps are stored in ET
        return value
    except (ValueError, TypeError):
        return None


def _season_start(sport, today):
    cross_year = sport in {"NBA", "NHL", "NFL", "NCAAB", "NCAAW", "NCAAF", "SOCCER"}
    if cross_year:
        return date(today.year if today.month >= 7 else today.year - 1, 7, 1)
    return date(today.year, 1, 1)


def _first(*values):
    return next((n for value in values if (n := number(value)) is not None), None)


def _bets(prediction, final, quotes):
    snapshot = _snapshot(prediction.get("lock_card_json"))
    market = dict(snapshot)
    # Old lock cards include default/model-equivalent numbers without a book
    # source. They are not evidence of an executable sportsbook price.
    for fields, source in (
        (("book_home_moneyline", "book_away_moneyline"),
         snapshot.get("book_moneyline_source") or snapshot.get("book_odds_source")),
        (("spread_price_home", "spread_price_away", "total_over_price", "total_under_price"),
         snapshot.get("book_odds_source")),
    ):
        if not str(source or "").strip() or not _safe_source(source):
            for field in fields:
                market.pop(field, None)
    from verified_event_times import get_start
    verified_start = get_start(
        str(prediction.get("sport") or "").upper(), prediction.get("game_id"),
        prediction.get("game_date"), prediction.get("home_team_id"), prediction.get("away_team_id"),
    )
    # Without a stored start time, use midnight ET as a conservative cutoff.
    # Never use an un-timestamped/latest price captured after the result.
    known_start = _stamp(verified_start) or _stamp(snapshot.get("event_date") or snapshot.get("start_time"))
    published = _stamp(snapshot.get("published_at"))
    if known_start is not None and published is not None and published > known_start:
        return {}
    cutoff = known_start or datetime.combine(
        date.fromisoformat(str(prediction["game_date"])[:10]), time.min, tzinfo=ET)
    for quote in sorted(quotes, key=lambda q: str(q.get("captured_at") or q.get("fetched_at") or "")):
        captured = _stamp(quote.get("captured_at") or quote.get("fetched_at"))
        source = quote.get("source") or quote.get("provider")
        if captured is None or captured > cutoff or not str(source or "").strip() or not _safe_source(source):
            continue
        if any(quote.get(field) and quote[field] != prediction.get(team)
               for field, team in (("home_team", "home_team_id"), ("away_team", "away_team_id"))):
            continue
        for line, fields in (
            ("spread", ("spread_price_home", "spread_price_away")),
            ("total", ("total_over_price", "total_under_price")),
        ):
            old, new = number(market.get("book_" + line)), number(quote.get(line))
            if number(snapshot.get("book_" + line)) is None and old != new and new is not None:
                for field in fields:
                    if number(snapshot.get(field)) is None:
                        market.pop(field, None)
        mapping = {
            "book_spread": ("spread",), "book_total": ("total",),
            "book_home_moneyline": ("home_ml", "home_moneyline"),
            "book_away_moneyline": ("away_ml", "away_moneyline"),
            "spread_price_home": ("spread_price_home",), "spread_price_away": ("spread_price_away",),
            "total_over_price": ("over_price", "total_over_price"),
            "total_under_price": ("under_price", "total_under_price"),
        }
        for key, aliases in mapping.items():
            if quote.get("ml_estimated") and "moneyline" in key:
                continue
            line = "spread" if key.startswith("spread_price_") else "total" if key.startswith("total_") else None
            if line:
                quote_line = number(quote.get(line))
                market_line = number(market.get("book_" + line))
                if quote_line is not None and market_line is not None and quote_line != market_line:
                    continue  # price is for a different line than the book's
            value = _first(*(quote.get(alias) for alias in aliases))
            if value is not None and (number(snapshot.get(key)) is None or (
                    key not in ("book_spread", "book_total") and number(market.get(key)) is None)):
                market[key] = value
    safe = _safe_source(snapshot.get("book_odds_source")) and not snapshot.get("book_ml_estimated")
    margin, actual = final["home_score"] - final["away_score"], final["home_score"] + final["away_score"]
    bets = {}
    for name, key, column in MODELS:
        probability = _first(snapshot.get(key), prediction.get(column) if column else None)
        home_from_spread = None
        if probability is None and name == "Efficiency":
            spread = _first(snapshot.get("efficiency_spread"), snapshot.get("disp_pl_spread"),
                            snapshot.get("our_spread"), prediction.get("lock_pl_spread"))
            if spread is not None:
                home_from_spread = spread >= 0
        if probability is None and home_from_spread is None:
            bets[("Moneyline", name)] = None
            continue
        if probability is not None:
            probability = probability * 100 if 0 <= probability <= 1 else probability
            if not 0 <= probability <= 100:
                bets[("Moneyline", name)] = None
                continue
        home = probability >= 50 if probability is not None else home_from_spread
        outcome = "win" if (margin > 0 if home else margin < 0) else "loss"
        bets[("Moneyline", name)] = (outcome, market.get(
            "book_home_moneyline" if home else "book_away_moneyline") if safe else None)
    for name, spread_key, total_key, spread_column, total_column in (
        ("Prediction Lab", "our_spread", "our_total", "lock_pl_spread", "lock_pl_total"),
        ("XSharp", "xgb_spread", "xgb_total", "lock_xs_spread", "lock_xs_total"),
    ):
        for kind, model, book in (
            ("Spread", _first(snapshot.get(spread_key), prediction.get(spread_column)), number(market.get("book_spread"))),
            ("Total", _first(snapshot.get(total_key), prediction.get(total_column)), number(market.get("book_total"))),
        ):
            bets[(kind, name)] = None
            if model is None or book is None or not _safe_source(snapshot.get("book_odds_source")):
                continue
            edge = model + book if kind == "Spread" else model - book
            if abs(edge) < 1e-9:
                continue  # No selection, not a push.
            actual_edge = margin + book if kind == "Spread" else actual - book
            outcome = "push" if abs(actual_edge) < 1e-9 else "win" if (edge > 0) == (actual_edge > 0) else "loss"
            field = ("spread_price_home" if edge > 0 else "spread_price_away") if kind == "Spread" else (
                "total_over_price" if edge > 0 else "total_under_price")
            bets[(kind, name)] = (outcome, market.get(field))
    return bets


def _league_key(value):
    name = re.sub(r"[^a-z0-9]", "", str(value or "").casefold())
    from soccer_league_catalog import _SOCCER_LEAGUE_CANONICAL
    for alias, canonical in _SOCCER_LEAGUE_CANONICAL.items():
        if re.sub(r"[^a-z0-9]", "", alias.casefold()) == name:
            return re.sub(r"[^a-z0-9]", "", canonical.casefold())
    return name


def report(database, sport, today=None, *, ranges=None, leagues=None):
    today = today or datetime.now(ET).date()
    yesterday, start = today - timedelta(days=1), _season_start(sport, today)
    windows = ranges if ranges is not None else {
        "Last Night": (yesterday, yesterday),
        "Last 7 Days": (yesterday - timedelta(days=6), yesterday),
        "Season": (start, today),
    }
    start = min(bounds[0] for bounds in windows.values())
    stop = max(bounds[1] for bounds in windows.values())
    published_models = [model for model in MODELS if sport != "WNBA" or model[0] not in ("Grinder2", "Takedown")]
    keys = ([("Moneyline", name) for name, _, _ in published_models]
            + [(market, name) for market in ("Spread", "Total") for name in ("Prediction Lab", "XSharp")])
    output = {window: {key: entry() for key in keys} for window in windows}
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=1) as conn:
        conn.row_factory = sqlite3.Row
        predictions = [dict(row) for row in conn.execute(
            "SELECT * FROM predictions WHERE sport=? AND date(game_date)>=? AND date(game_date)<=?",
            (sport, start.isoformat(), stop.isoformat()))]
        finals = [dict(row) for row in conn.execute(
            "SELECT * FROM games WHERE sport=? AND date(game_date)>=? AND date(game_date)<=? "
            "AND home_score IS NOT NULL AND away_score IS NOT NULL",
            (sport, start.isoformat(), stop.isoformat()))]
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        quotes = defaultdict(list)
        for table in ("price_snapshots", "betting_lines"):
            if table in tables:
                for row in conn.execute(
                    f"SELECT * FROM {table} WHERE sport=? AND date(game_date)>=? AND date(game_date)<=?",
                    (sport, start.isoformat(), stop.isoformat())):
                    quotes[str(row["game_id"])].append(dict(row))
    by_id = {str(g["game_id"]): g for g in finals}
    by_match = defaultdict(list)
    for game in finals:
        by_match[(str(game["game_date"])[:10], game["home_team_id"], game["away_team_id"])].append(game)
    for prediction in predictions:
        day = str(prediction["game_date"])[:10]
        final = by_id.get(str(prediction["game_id"]))
        matches = by_match[(day, prediction["home_team_id"], prediction["away_team_id"])]
        if final is None and len(matches) == 1:
            final = matches[0]  # NHL schedule and prediction IDs may differ.
        if final is None or str(final.get("status") or "").lower() not in (
            "", "final", "complete", "completed", "closed", "post", "status_final", "status_final_ot",
        ):
            continue
        if (final["home_team_id"], final["away_team_id"], str(final["game_date"])[:10]) != (
            prediction["home_team_id"], prediction["away_team_id"], day,
        ):
            continue
        if leagues is not None:
            allowed = {_league_key(value) for value in leagues}
            actual = _league_key(prediction.get("league"))
            if actual not in allowed:
                actual = _league_key(final.get("league"))
            if actual not in allowed:
                continue
        bets = _bets(prediction, final, quotes[str(prediction["game_id"])] + (
            quotes[str(final["game_id"])] if final["game_id"] != prediction["game_id"] else []))
        for window, (first, last) in windows.items():
            if not first.isoformat() <= day <= last.isoformat():
                continue
            for key in keys:
                bet = bets.get(key)
                if bet:
                    settle(output[window][key], *bet)
                else:
                    output[window][key]["missing_inputs"] += 1
    return {window: {key: finish(bucket) for key, bucket in rows.items()} for window, rows in output.items()}


def render_report(data):
    sections = []
    for window, rows in data.items():
        lines = []
        for (market, model), row in rows.items():
            decided = row["wins"] + row["losses"]
            record = f'{row["wins"]}-{row["losses"]}-{row["pushes"]}' if row["graded"] else "N/A"
            win = f'{100 * row["wins"] / decided:.1f}%' if decided else "N/A"
            roi = f'{row["roi_pct"]:+.2f}%' if row["roi_pct"] is not None else "N/A"
            units = f'{row["units_won"]:+.2f}u' if row["units_risked"] else "N/A"
            note = row["reason"] or (
                f'{row["missing_odds"]} outcomes excluded from ROI because prices were not saved.'
                if row["missing_odds"] else "")
            lines.append(
                f'<tr><th scope="row">{escape(market)} · {escape(model)}</th>'
                f'<td>{record}</td><td>{win}</td><td title="{escape(note, quote=True)}">{roi}</td>'
                f'<td>{row["units_risked"]}/{row["graded"]}</td><td>{units}</td></tr>'
                + (f'<tr><td colspan="6" class="results-roi-note">{escape(note)}</td></tr>' if note else ""))
        sections.append(f'<h3>{escape(window)}</h3><div style="overflow-x:auto"><table>'
                        '<thead><tr><th>Market · Model</th><th>W-L-P</th><th>Win %</th>'
                        '<th>ROI</th><th>Priced / Graded</th><th>Net units</th></tr></thead>'
                        f'<tbody>{"".join(lines)}</tbody></table></div>')
    return ('<section id="published-results-roi"><h2>Model Results &amp; ROI</h2>'
            '<p>One unit per priced settled selection. ROI uses recorded sportsbook prices, not win percentage. '
            'Unpriced selections are excluded from ROI; pushes return the stake.</p>'
            + "".join(sections) + '</section>')


def remove_duplicate_consensus_fallbacks(html):
    """Remove only known zero-record stubs when another real board is present."""
    for identity, description in (
        ("pl-consensus-records", r"Model agreement on this results slate\."),
        ("pl-books-pl-records", r"(?:Books|Market) favorite versus Prediction Lab favorite\."),
    ):
        opening = r'<div\b[^>]*\bid=["\']' + identity + r'["\'][^>]*>'
        if len(re.findall(opening, html, re.I)) < 2:
            continue
        stub = (
            r'\s*' + opening + r'\s*<h2[^>]*>[^<]*</h2>\s*'
            r'<p\b[^>]*>\s*' + description + r'\s*</p>\s*'
            r'<table\b[^>]*>.*?</table>\s*</div>\s*'
        )
        html = re.sub(stub, '', html, flags=re.I | re.S)
    return html


def cleanup_results_extras(html, sport):
    html = re.sub(
        r'<section\b[^>]*\bid=["\']published-results-roi["\'][^>]*>.*?</section>',
        '', html, flags=re.I | re.S,
    )
    html = re.sub(
        r'<div\b[^>]*class=["\']daily-rec["\'][^>]*>\s*'
        r'(?:Book )?ROI\s*:?\s*see Model Results (?:&amp;|&) ROI below\s*</div>',
        '', html, flags=re.I,
    )
    return remove_duplicate_consensus_fallbacks(html) if sport == "NFL" else html


def _board_season(sport, today):
    """The site's already-loaded calendar; never a visitor-thread API call."""
    main = sys.modules.get("NHL77FINAL")
    window = (getattr(main, "_SEASON_WINDOWS", {}) or {}).get(sport)
    if not window:
        return _season_start(sport, today), today
    (sm, sd), (em, ed) = window
    cross = (sm, sd) > (em, ed)
    if sport == "NHL" and today.year >= 2026:
        sm, sd = 9, 29
    year = today.year if (today.month, today.day) >= (sm, sd) else today.year - 1
    if sport == "NHL":
        sm, sd = (9, 29) if year >= 2026 else (10, 1)
        em, ed = 4, 30
        cross = True
    first, last = date(year, sm, sd), date(year + int(cross), em, ed)
    if sport == "NFL":
        cached = getattr(main, "_NFL_REG_SEASON_START_CACHE", None)
        if isinstance(cached, tuple) and cached[0] == year:
            try:
                first = date.fromisoformat(cached[1])
            except (TypeError, ValueError):
                pass
    return first, min(today, last)


def _board_leagues(sport):
    if sport != "SOCCER":
        return None
    from flask import has_request_context, request
    if not has_request_context():
        return None
    from soccer_league_catalog import _SOCCER_LEAGUE_CANONICAL, soccer_leagues_for_region
    raw = (request.args.get("league") or "").strip()
    if raw and raw.lower() not in {"all", "*"}:
        key = _league_key(raw)
        matches = {value for value in _SOCCER_LEAGUE_CANONICAL.values() if _league_key(value) == key}
        return tuple(sorted(matches))
    region = (request.args.get("region") or "").strip().lower()
    if region == "live":
        return ()  # Do not price an unverified dynamic league scope as all leagues.
    return tuple(soccer_leagues_for_region(region)) if region and region != "all" else None


def augment(html, sport, database):
    if not html or sport not in SPORTS:
        return html
    today = datetime.now(ET).date()
    stamp = _db_stamp(database)
    leagues = _board_leagues(sport)
    html_key = (
        sport,
        hashlib.sha256(html.encode("utf-8", "replace")).hexdigest(),
        str(database),
        stamp,
        today.isoformat(),
        tuple(leagues) if leagues is not None else None,
    )
    with _LOCK:
        cached_html = _HTML_CACHE.get(html_key)
    if cached_html is not None:
        return cached_html
    html = cleanup_results_extras(html, sport)
    from results_board_rows import regions, visible_ranges, enrich_existing_boards
    if not regions(html):
        return html
    if leagues == ():
        return html
    ranges = visible_ranges(html, today, _board_season(sport, today))
    key = (str(database), sport, tuple((name, a.isoformat(), b.isoformat()) for name, (a, b) in sorted(ranges.items())),
           tuple(leagues) if leagues is not None else None)
    with _LOCK:
        cached = _CACHE.get(key)
    if cached and cached[0] == stamp and clock.monotonic() - cached[1] < 600:
        data = cached[2]
    else:
        try:
            data = report(database, sport, today, ranges=ranges, leagues=leagues)
        except (sqlite3.Error, ValueError, TypeError, KeyError):
            return html
        with _LOCK:
            _CACHE[key] = (stamp, clock.monotonic(), data)
            while len(_CACHE) > 64:
                _CACHE.pop(next(iter(_CACHE)))
    out = enrich_existing_boards(html, sport, data)
    with _LOCK:
        _HTML_CACHE[html_key] = out
        while len(_HTML_CACHE) > 32:
            _HTML_CACHE.pop(next(iter(_HTML_CACHE)))
    return out


def install(app, database):
    from flask import request
    @app.after_request
    def customer_results_roi(response):
        match = re.fullmatch(r"/(?:classic/)?([a-z]+)-results/?", request.path)
        if not match or response.status_code != 200 or response.mimetype != "text/html" or response.headers.get("Content-Encoding"):
            return response
        sport = match[1].upper()
        if sport not in SPORTS:
            return response
        try:
            response.set_data(augment(response.get_data(as_text=True), sport, database))
        except (sqlite3.Error, ValueError, TypeError, KeyError):
            app.logger.warning("Recorded-price results report unavailable for %s", sport)
        return response
