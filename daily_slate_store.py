"""Local schedule evidence. Never fetch on a visitor request or alter forecasts."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

from daily_slate_integrity import ET, SPORTS, card_identity, reconcile, source_manifest, official_cfl_manifest

DIRECTORY = Path(__file__).resolve().parent / ".cache" / "daily_slates"
MAX_AGE = 30 * 60
_LOCK = threading.RLock()
_PARTS = {}
_REPAIR_AT = {}
_PATHS = {
    "baseball/mlb": "MLB", "football/nfl": "NFL", "basketball/nba": "NBA",
    "hockey/nhl": "NHL", "basketball/wnba": "WNBA",
    "basketball/mens-college-basketball": "NCAAB",
    "basketball/womens-college-basketball": "NCAAW",
    "football/college-football": "NCAAF", "mma/ufc": "UFC", "golf/pga": "GOLF",
    "tennis/atp": "TENNIS", "tennis/wta": "TENNIS", "soccer/all": "SOCCER",
}


def _file(sport, day):
    if sport not in SPORTS or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("Invalid daily schedule key")
    return DIRECTORY / f"{sport}.{day}.json"


def save_manifest(manifest, *, captured=None):
    stamp = time.time() if captured is None else captured
    data = dict(manifest, captured_at=stamp)
    path = _file(data["sport"], data["date"])
    with _LOCK:
        existing = load_manifest(data["sport"], data["date"])
        if existing and float(existing["captured_at"]) > stamp:
            return existing
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
    return data


def load_manifest(sport, day, *, now=None):
    try:
        data = json.loads(_file(sport, day).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("fixtures"), list):
            return None
        if not isinstance(data.get("verified"), bool) or any(
            not isinstance(item, dict) or not all(key in item for key in ("id", "home", "away", "status"))
            for item in data["fixtures"]
        ):
            return None
        age = (time.time() if now is None else now) - float(data["captured_at"])
        if data.get("sport") != sport or data.get("date") != day or not 0 <= age <= MAX_AGE:
            return None
        return data
    except (OSError, ValueError, TypeError, KeyError):
        return None


def record_scoreboard(url, data, *, captured=None):
    """Record an existing successful scoreboard response, never perform HTTP."""
    parsed = urlsplit(url)
    if parsed.hostname not in {"site.api.espn.com", "site.web.api.espn.com"}:
        return
    match = re.fullmatch(r"/apis/site/v2/sports/(.+)/scoreboard", parsed.path.rstrip("/"))
    sport = _PATHS.get(match[1]) if match else None
    if not sport or not isinstance(data, dict) or not isinstance(data.get("events"), list):
        return
    query = parse_qs(parsed.query)
    if sport in {"NCAAB", "NCAAW", "NCAAF"}:
        if query.get("groups") != (["80"] if sport == "NCAAF" else ["50"]):
            return  # A ranked/conference-only response cannot certify the full product.
    from verified_event_times import observe_scoreboard
    observe_scoreboard(url, data, observed_at=captured)
    dates = query.get("dates", [])
    today = datetime.now(ET).date()
    if dates:
        try:
            bounds = dates[0].split("-")
            first = datetime.strptime(bounds[0], "%Y%m%d").date()
            last = datetime.strptime(bounds[-1], "%Y%m%d").date()
        except ValueError:
            return
        if not first <= today + timedelta(days=7) or last < today:
            return
    else:
        first = last = today
    first, last = max(first, today), min(last, today + timedelta(days=7))
    stamp = time.time() if captured is None else captured
    with _LOCK:
        for n in range((last - first).days + 1):
            day = (first + timedelta(days=n)).isoformat()
            raw = data
            evidence_stamp = stamp
            if sport == "TENNIS":
                tour = match[1].split("/")[-1]
                _PARTS[(day, tour)] = (stamp, data)
                parts = [_PARTS.get((day, name)) for name in ("atp", "wta")]
                if any(not part or not 0 <= stamp - part[0] <= MAX_AGE for part in parts):
                    continue
                raw = {"events": [event for part in parts for event in part[1]["events"]]}
                evidence_stamp = min(part[0] for part in parts)
            manifest = source_manifest(sport, raw, day, scope=match[1])
            limit = query.get("limit", [])
            if limit and limit[0].isdigit() and len(data["events"]) >= int(limit[0]):
                manifest.update(verified=False, reason="Provider response reached its event limit.")
            manifest["source"] = url
            save_manifest(manifest, captured=evidence_stamp)


def capture_cache(cache, sport):
    """Run after the existing background renderer, not on the visitor thread."""
    for url, entry in list(cache.items()):
        if not isinstance(entry, dict):
            continue
        stamp = entry.get("ts")
        if not isinstance(stamp, (int, float)) or not 0 <= time.time() - stamp <= MAX_AGE:
            continue
        path = urlsplit(url).path
        if any(name == sport and f"/{key}/scoreboard" in path for key, name in _PATHS.items()):
            record_scoreboard(url, entry.get("data"), captured=stamp)


def allow_repair(slug, tier, *, now=None):
    stamp = time.monotonic() if now is None else now
    with _LOCK:
        previous = _REPAIR_AT.get((slug, tier))
        if previous is not None and stamp - previous < 90:
            return False
        _REPAIR_AT[(slug, tier)] = stamp
        return True


def _today_ids(payload, sport, day):
    from slate_freshness import current_payload
    cards = current_payload(payload or {}, day=day)["cards"]
    return {card_identity(card, sport) for card in cards
            if str(card.get("date") or "")[:10] == day and not card.get("isFinal")
            and card_identity(card, sport)}


def feed_status(slug, payload, *, tier=None, other_feed=None, day=None):
    """Full-feed metadata; a single response page is never certified by itself."""
    sport = slug.removesuffix("-picks").upper()
    day = day or datetime.now(ET).date().isoformat()
    manifest = load_manifest(sport, day)
    if manifest:
        result = reconcile(manifest, (payload or {}).get("cards") or [])
    else:
        result = {"state": "unverified", "expected": None,
                  "reason": "A fresh provider schedule has not yet been recorded."}
    result = dict(result, date=day, scope="full-current-day-feed")
    if other_feed and tier in {"guest", "free", "member"} and sport in SPORTS:
        own = _today_ids(payload, sport, day)
        missing = set()
        for other_tier in ("guest", "free", "member"):
            if other_tier == tier:
                continue
            saved = other_feed(slug, other_tier)
            if saved:
                missing |= _today_ids(saved[1], sport, day) - own
        if missing:
            result.update(state="incomplete", tier_missing_ids=sorted(missing))
    return result


def safe_record(url, data):
    """Evidence collection must not break a successful provider fetch."""
    try:
        record_scoreboard(url, data)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass


def safe_record_official_cfl(data):
    """Observe the official rounds already fetched by the existing collector."""
    if not isinstance(data, list):
        return
    try:
        today = datetime.now(ET).date()
        for n in range(8):
            day = (today + timedelta(days=n)).isoformat()
            save_manifest(official_cfl_manifest(data, day))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
