"""Paint stored market prices onto NCAAB / NCAAW cards.

Reads betting_lines that are already saved. Does not fetch ESPN again.
Kalshi is only a backup when both sides have a real two-sided price.
One-cent markets stay N/A. Model boxes are not touched.
"""
from __future__ import annotations

import re
import time
import math
import json
import logging
import os
from pathlib import Path
import threading
from html import escape

_BOOKS_ROWS = re.compile(
    r'(<div class="ml-line face-books-ml">\s*'
    r'<span class="ml-src books">Market Odds(?:\s*<span[^>]*>.*?</span>)?</span>\s*)'
    r'<span class="ml-num[^"]*">(.*?)</span>'
    r'(\s*<button\b[^>]*class="(?:h2h-info-btn|pl-info-btn)"[^>]*>.*?</button>)?',
    re.I | re.S,
)

_BOOKS_NA = re.compile(
    r'(<div class="ml-line face-books-ml">\s*'
    r'<span class="ml-src books">Market Odds(?:\s*<span[^>]*>.*?</span>)?</span>\s*)'
    r'<span class="ml-num[^"]*">\s*(?:N/A|—|–|-)\s*</span>'
    r'(?:\s*<button\b[^>]*class="h2h-info-btn"[^>]*>.*?</button>)?',
    re.I | re.S,
)
_SPREAD_NA = re.compile(
    r'(<td class="market-k">Spread</td>\s*<td class="val-books">)\s*'
    r'(?:<span\b[^>]*>\s*)?(?:N/A|—|–|-)(?:\s*</span>)?\s*(?:<button\b[^>]*class="(?:h2h-info-btn|pl-info-btn)"[^>]*>.*?</button>)?(?=\s*</td>)',
    re.I | re.S,
)
_TOTAL_NA = re.compile(
    r'(<td class="market-k">Total</td>\s*<td class="val-books">)\s*'
    r'(?:<span\b[^>]*>\s*)?(?:N/A|—|–|-)(?:\s*</span>)?\s*(?:<button\b[^>]*class="(?:h2h-info-btn|pl-info-btn)"[^>]*>.*?</button>)?(?=\s*</td>)',
    re.I | re.S,
)
_GAME_ID = re.compile(r'data-game-id="([^"]+)"')
_KALSHI_CACHE = {}
_KALSHI_TTL = 600
_KALSHI_DIR = Path(__file__).resolve().parent / ".cache/college_market_quotes"
_BACKUP_THREAD = None
_BACKUP_LOCK = threading.Lock()
_KALSHI_LABEL = (
    'Market Odds <span class="market-source-note" '
    'title="Includes Kalshi contract-price equivalents before fees; '
    'not a sportsbook quote.">Includes Kalshi</span>'
)


def label_kalshi_moneylines(html):
    """Identify prediction-market equivalents without changing displayed prices."""
    def label(match):
        if "market-source-note" in match.group(1):
            return match.group(0)
        return match.group(0).replace("Market Odds", _KALSHI_LABEL, 1)
    return _BOOKS_ROWS.sub(label, html)


def strip_kalshi_moneylines(html):
    """A cached member equivalent must not become a free sportsbook quote."""
    def strip(match):
        label = match.group(1)
        if "market-source-note" not in label:
            return match.group(0)
        label = re.sub(r'\s*<span\b[^>]*class="market-source-note"[^>]*>.*?</span>',
                       "", label, flags=re.I | re.S)
        return label + '<span class="ml-num ">N/A</span>'
    return _BOOKS_ROWS.sub(strip, html)


def _half(value):
    number = round(float(value) * 2) / 2
    if number == int(number):
        return str(int(number))
    return f"{number:.1f}"


def _posted_ml_ok(away_ml, home_ml):
    """A posted price inside the site's own range. One-cent lines are outside it."""
    try:
        away = int(round(float(away_ml)))
        home = int(round(float(home_ml)))
    except (TypeError, ValueError, OverflowError):
        return False
    return 100 <= abs(away) <= 10000 and 100 <= abs(home) <= 10000


def _ml_html(price):
    try:
        number = int(round(float(price)))
    except (TypeError, ValueError, OverflowError):
        return None
    if abs(number) < 100:
        return None
    kind = "fav" if number < 0 else "dog"
    text = str(number) if number < 0 else f"+{number}"
    return f'<span class="ml-num {kind}">{text}</span>'


def _spread_text(book_spread, home, away):
    """book_spread < 0 means the home team is favored."""
    signed = round(float(-book_spread) * 2) / 2
    if signed == 0:
        return "PK"
    if signed > 0:
        return f"{home} -{_half(signed)}"
    return f"{away} -{_half(abs(signed))}"


def _real_book_row(row):
    source = str((row or {}).get("source") or "").lower()
    if any(word in source for word in ("synthetic", "model", "engine", "internal")):
        return False
    return any(word in source for word in ("espn", "pl_book_odds", "draftkings", "odds_api"))


def _number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _needs_market(html):
    return (
        any(m.group(2).strip() in ("N/A", "—", "–", "-", "") for m in _BOOKS_ROWS.finditer(html))
        or bool(_SPREAD_NA.search(html) or _TOTAL_NA.search(html))
    )


def payout_to_american(multiplier):
    """American price from a payout multiplier. M >= 2 is plus, M < 2 is minus."""
    try:
        em = float(multiplier)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(em) or em <= 1:
        return None
    if em >= 2:
        number = int(round(100 * (em - 1)))
    else:
        number = int(round(-100 / (em - 1)))
    if abs(number) < 100 or abs(number) > 10000:
        return None
    return number


def price_to_american(price):
    """Kalshi contract price (dollars for a $1 payout) to American odds."""
    try:
        number = float(price)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0 or number >= 1:
        return None
    return payout_to_american(1.0 / number)




def _normalized_probability(away_bid, away_ask, home_bid, home_ask):
    """Calculate normalized probabilities from Kalshi contract prices, removing overround.

    Returns (away_prob, home_prob) where away_prob + home_prob = 1.0
    Returns (None, None) if prices are invalid.
    """
    try:
        away_px = _side_price(away_bid, away_ask)
        home_px = _side_price(home_bid, home_ask)
    except (TypeError, ValueError):
        return None, None
    if away_px is None or home_px is None:
        return None, None
    if away_px <= 0.01 or home_px >= 0.99:
        return None, None
    # Raw implied probabilities (before overround removal)
    away_raw = away_px
    home_raw = home_px
    # Normalize: divide by sum to remove overround
    total = away_raw + home_raw
    if total <= 0 or total >= 2.0:  # sanity check
        return None, None
    away_norm = away_raw / total
    home_norm = home_raw / total
    return away_norm, home_norm


def american_from_normalized(p):
    """Convert a normalized probability (0-1) to American odds.

    p >= 50%: American = -100 * p / (1-p)
    p < 50%: American = 100 * (1-p) / p
    """
    if p is None or p <= 0 or p >= 1:
        return None
    if p >= 0.5:
        return int(-100 * p / (1 - p))
    return int(100 * (1 - p) / p)


def _side_price(bid, ask):
    """Actual YES ask before fees, with two-sided liquidity checks."""
    try:
        bid_n = float(bid)
        ask_n = float(ask)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(bid_n) or not math.isfinite(ask_n):
        return None
    if bid_n <= 0.01 or ask_n >= 0.99 or ask_n < bid_n:
        return None
    if ask_n - bid_n > 0.20:
        return None
    return ask_n


def kalshi_moneylines(away_quote, home_quote):
    """American prices for both sides using normalized Kalshi probabilities.
    
    Uses normalized probability (removing overround) instead of raw ask price,
    so 98¢/3¢ becomes ~97%/3% not 98%/2%. Returns None when either side
    lacks usable liquidity.
    """
    away_px = _side_price(away_quote.get("bid"), away_quote.get("ask"))
    home_px = _side_price(home_quote.get("bid"), home_quote.get("ask"))
    if away_px is None or home_px is None:
        return None
    away_prob, home_prob = _normalized_probability(
        away_quote.get("bid"), away_quote.get("ask"),
        home_quote.get("bid"), home_quote.get("ask"),
    )
    if away_prob is None or home_prob is None:
        return None
    away_ml = american_from_normalized(away_prob)
    home_ml = american_from_normalized(home_prob)
    if away_ml is None or home_ml is None:
        return None
    return away_ml, home_ml


def _paint(html, away_ml, home_ml, spread_text, total_text, kalshi=False):
    away_bit = _ml_html(away_ml)
    home_bit = _ml_html(home_ml)
    # Match both team positions, including prices already shown. Never overwrite
    # a posted value or assign a home's price to the away team when only one is blank.
    matches = list(_BOOKS_ROWS.finditer(html))
    if len(matches) == 2:
        for match, bit in reversed(list(zip(matches, (away_bit, home_bit)))):
            if bit and match.group(2).strip() in ("N/A", "—", "–", "-", ""):
                label = match.group(1)
                if kalshi:
                    label = label.replace("Market Odds", _KALSHI_LABEL, 1)
                html = html[:match.start()] + label + bit + html[match.end():]

    def _keep_label(text):
        def repl(match):
            return match.group(1) + text
        return repl

    if spread_text:
        html = _SPREAD_NA.sub(_keep_label(spread_text), html, count=1)
    if total_text:
        html = _TOTAL_NA.sub(_keep_label(total_text), html, count=1)
    return html


def stamp_cards(cards, lines_by_game, kalshi_quotes=None):
    """Return cards with Market Odds filled. Does not change model boxes."""
    quotes = kalshi_quotes or {}
    out = []
    for card in cards or []:
        if not isinstance(card, dict):
            out.append(card)
            continue
        html = card.get("html") or ""
        if card.get("isFinal") or re.search(r'class="game-time"[^>]*>[^<]*\bFINAL\b', html, re.I):
            out.append(card)
            continue
        if not _needs_market(html):
            out.append(card)
            continue
        game_id = (_GAME_ID.search(html).group(1) if _GAME_ID.search(html) else "") or ""
        away = card.get("away") or ""
        home = card.get("home") or ""
        row = lines_by_game.get(game_id)
        spread_text = total_text = None
        away_ml = home_ml = None
        kalshi = False
        if row and _real_book_row(row):
            kalshi = "kalshi" in str(row.get("source") or "").lower()
            home_ml = row.get("home_moneyline")
            away_ml = row.get("away_moneyline")
            spread = _number(row.get("spread"))
            total = _number(row.get("total"))
            if spread is not None:
                spread_text = escape(_spread_text(spread, home, away))
            if total is not None and total > 0:
                total_text = _half(total)
        if not _posted_ml_ok(away_ml, home_ml):
            away_ml = home_ml = None
            quote = quotes.get((str(card.get("date") or "")[:10], away, home))
            if quote:
                prices = kalshi_moneylines(quote.get("away") or {}, quote.get("home") or {})
                if prices:
                    away_ml, home_ml = prices
                    kalshi = True
        painted = _paint(html, away_ml, home_ml, spread_text, total_text, kalshi=kalshi)
        if painted == html:
            out.append(card)
            continue
        updated = dict(card)
        updated["html"] = painted
        out.append(updated)
    return out


_DROP_WORDS = {
    "university", "college", "lady", "the", "of",
    "royals", "pioneers", "lumberjacks", "lions", "bulldogs",
    "eagles", "bears", "tigers", "hawks", "wildcats", "aggies",
    "cougars", "huskies", "broncos", "rams", "owls", "spartans",
}
_DIRECTION = {"northern", "southern", "eastern", "western", "central", "north", "south", "east", "west"}
_QUALIFIER = {"state", "st", "tech", "am"}


def _norm_name(name):
    text = re.sub(r"[^a-z0-9]+", " ", (name or "").lower())
    text = text.replace(" a m ", " am ").replace(" a&m ", " am ")
    return [part for part in text.split() if part and part not in _DROP_WORDS]


def _names_match(card_name, kalshi_name):
    left = set(_norm_name(card_name))
    right = set(_norm_name(kalshi_name))
    if not left or not right:
        return False
    shared = left & right
    if not shared:
        return False
    if shared <= _DIRECTION:
        return False
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    if not shorter <= longer and not (shorter - _QUALIFIER) <= longer:
        return False
    extra = longer - shorter
    if extra & _QUALIFIER and not (shorter & _QUALIFIER):
        return False
    return True


def match_kalshi_games(cards, markets):
    """Pair card (date, away, home) to Kalshi bid/ask when both sides match.

    Prefers direct event_ticker matching when the card carries one;
    otherwise falls back to date + team-name matching.
    """
    by_event = {}
    for market in markets or []:
        event = market.get("event_ticker") or ""
        if not event:
            continue
        by_event.setdefault(event, []).append(market)
    found = {}
    for card in cards or []:
        day = str(card.get("date") or "")[:10]
        if len(day) < 10:
            continue
        # Direct event_ticker match first (fastest, most reliable).
        event_ticker = card.get("event_ticker") or card.get("kalshi_event_ticker")
        if event_ticker and event_ticker in by_event:
            sides = by_event[event_ticker]
            away_m = home_m = None
            for side in sides:
                label = side.get("yes_sub_title") or ""
                away_name = card.get("away") or ""
                home_name = card.get("home") or ""
                if _names_match(away_name, label):
                    away_m = side
                elif _names_match(home_name, label):
                    home_m = side
            if away_m and home_m and away_m is not home_m:
                found[(day, away_name, home_name)] = {
                    "away": {"bid": away_m.get("yes_bid_dollars"), "ask": away_m.get("yes_ask_dollars")},
                    "home": {"bid": home_m.get("yes_bid_dollars"), "ask": home_m.get("yes_ask_dollars")},
                }
                continue
        # Fallback: date + team-name matching.
        yy, month, dd = day[2:4], day[5:7], day[8:10]
        months = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
        stamp = f"{yy}{months[int(month) - 1]}{dd}".upper()
        away = card.get("away") or ""
        home = card.get("home") or ""
        for event, sides in by_event.items():
            if stamp not in event.upper():
                continue
            away_m = home_m = None
            for side in sides:
                label = side.get("yes_sub_title") or ""
                if _names_match(away, label):
                    away_m = side
                elif _names_match(home, label):
                    home_m = side
            if not away_m or not home_m or away_m is home_m:
                continue
            found[(day, away, home)] = {
                "away": {"bid": away_m.get("yes_bid_dollars"), "ask": away_m.get("yes_ask_dollars")},
                "home": {"bid": home_m.get("yes_bid_dollars"), "ask": home_m.get("yes_ask_dollars")},
            }
            break
    return found


def load_lines(conn, sport, game_ids):
    ids = [gid for gid in game_ids if gid]
    if not ids:
        return {}
    found = {}
    chunk = 400
    for start in range(0, len(ids), chunk):
        part = ids[start:start + chunk]
        marks = ",".join("?" * len(part))
        rows = conn.execute(
            f"""SELECT game_id, spread, total, home_moneyline, away_moneyline, source
                FROM betting_lines WHERE sport=? AND game_id IN ({marks})
                ORDER BY fetched_at DESC""",
            [sport, *part],
        ).fetchall()
        for row in rows:
            gid = str(row["game_id"] if hasattr(row, "keys") else row[0])
            record = dict(row) if hasattr(row, "keys") else {
                    "game_id": row[0], "spread": row[1], "total": row[2],
                    "home_moneyline": row[3], "away_moneyline": row[4], "source": row[5],
                }
            if _real_book_row(record) and gid not in found:
                from espn_full_slate import without_legacy_estimates
                found[gid] = without_legacy_estimates(record)
    return found


def apply_market_odds(cards, sport, conn, network=True, allow_kalshi=True):
    """Fill blank Market Odds from saved lines, then Kalshi for the rest."""
    if not allow_kalshi:
        cards = [dict(card, html=strip_kalshi_moneylines(card.get("html") or ""))
                 if isinstance(card, dict) else card for card in cards or []]
    blank = []
    ids = []
    for card in cards or []:
        if not isinstance(card, dict) or card.get("isFinal"):
            continue
        html = card.get("html") or ""
        match = _GAME_ID.search(html)
        if match:
            ids.append(match.group(1))
        if _needs_market(html):
            blank.append(card)
    if not blank:
        return list(cards or [])
    lines = load_lines(conn, sport, ids) if conn is not None else {}
    missing = []
    for card in blank:
        match = _GAME_ID.search(card.get("html") or "")
        gid = match.group(1) if match else ""
        row = lines.get(gid)
        if not (row and _real_book_row(row) and _posted_ml_ok(row.get("away_moneyline"), row.get("home_moneyline"))):
            missing.append(card)
    quotes = {}
    if missing and allow_kalshi:
        if network:
            quotes = kalshi_quotes_for(sport, missing)
        else:
            cached = saved_kalshi_markets(sport)
            if cached and time.time() - cached[0] < _KALSHI_TTL:
                quotes = match_kalshi_games(missing, cached[1])
    return stamp_cards(cards, lines, quotes)


def kalshi_quotes_for(sport, cards):
    """Open Kalshi markets for cards that still need a backup price. Cached.

    Tries the event endpoint (fetch_event_markets) for each card's event
    ticker first — faster and more reliable than fetching every market for
    the sport. Falls back to the full sport market list when no event
    ticker is available.
    """
    now = time.time()
    cached = _KALSHI_CACHE.get(sport)
    markets = None
    if cached and now - cached[0] < _KALSHI_TTL:
        markets = cached[1]
    else:
        try:
            from kalshi_nba.client import fetch_sport_markets
            markets = fetch_sport_markets(sport, status="open")
            _KALSHI_CACHE[sport] = (now, markets)
        except Exception:
            markets = cached[1] if cached else []

    # If we have event tickers on the cards, fetch those events directly
    # for more targeted (and complete) market coverage.
    event_markets = []
    for card in cards or []:
        event_ticker = card.get("event_ticker") or card.get("kalshi_event_ticker")
        if not event_ticker:
            continue
        try:
            from kalshi_nba.client import fetch_event_markets
            em = fetch_event_markets(event_ticker, status="open")
            event_markets.extend(em)
        except Exception:
            continue

    all_markets = (markets or []) + event_markets
    return match_kalshi_games(cards, all_markets)


def saved_kalshi_markets(sport):
    """Fresh actual bids/asks only; no HTTP and no midpoint reconstruction."""
    cached = _KALSHI_CACHE.get(sport)
    if cached and 0 <= time.time() - cached[0] < _KALSHI_TTL:
        return cached
    if sport not in {"NCAAB", "NCAAW"}:
        return None
    try:
        raw = json.loads((_KALSHI_DIR / f"{sport}.json").read_text())
        stamp = float(raw["ts"])
        if raw.get("sport") == sport and isinstance(raw.get("markets"), list) and 0 <= time.time() - stamp < _KALSHI_TTL:
            cached = (stamp, raw["markets"])
            _KALSHI_CACHE[sport] = cached
            return cached
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def refresh_kalshi_markets(sport):
    """Explicit off-request maintenance; never writes forecasts or book odds."""
    if sport not in {"NCAAB", "NCAAW"}:
        return
    from kalshi_nba.client import fetch_sport_markets
    markets = fetch_sport_markets(sport, status="open")
    stamp = time.time()
    _KALSHI_DIR.mkdir(parents=True, exist_ok=True)
    target = _KALSHI_DIR / f"{sport}.json"
    temporary = target.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"sport": sport, "ts": stamp, "markets": markets}, allow_nan=False))
    temporary.replace(target)
    _KALSHI_CACHE[sport] = (stamp, markets)


def start_backup():
    """One sequential refresh loop, never on a visitor thread."""
    global _BACKUP_THREAD
    with _BACKUP_LOCK:
        if _BACKUP_THREAD is not None and _BACKUP_THREAD.is_alive():
            return
        def run():
            while True:
                for sport in ("NCAAB", "NCAAW"):
                    try:
                        if saved_kalshi_markets(sport) is None:
                            refresh_kalshi_markets(sport)
                    except Exception:
                        logging.getLogger(__name__).warning("College backup quotes unavailable for %s", sport)
                time.sleep(_KALSHI_TTL / 2)
        _BACKUP_THREAD = threading.Thread(target=run, daemon=True, name="college-market-backup")
        _BACKUP_THREAD.start()
