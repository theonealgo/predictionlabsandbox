"""Exact event-time evidence for already-saved quotes; lookup never performs HTTP."""
from datetime import datetime, timezone
from collections import defaultdict
from html import unescape
import json
import fcntl
import os
from pathlib import Path
import re
import threading
import unicodedata
from urllib.parse import urlencode, urlsplit
import sqlite3

from daily_slate_integrity import ET, SPORTS, source_manifest

DIRECTORY = Path(__file__).resolve().parent / ".cache" / "verified_event_times"
_LOCK = threading.RLock()
_CACHE = {}
_SCOREBOARDS = {
    "NBA": "basketball/nba", "NHL": "hockey/nhl", "MLB": "baseball/mlb",
    "NFL": "football/nfl", "NCAAF": "football/college-football",
    "NCAAB": "basketball/mens-college-basketball", "NCAAW": "basketball/womens-college-basketball",
    "WNBA": "basketball/wnba", "SOCCER": "soccer/all",
}


def _path(sport, day):
    if sport not in SPORTS or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("Invalid event-time key")
    return DIRECTORY / f"{sport}.{day}.json"


def _name(value):
    value = unicodedata.normalize("NFKD", unescape(str(value or ""))).casefold().replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", value)


def _load(sport, day):
    try:
        path = _path(sport, day)
        stamp = path.stat().st_mtime_ns
        with _LOCK:
            hit = _CACHE.get(str(path))
            if hit and hit[0] == stamp:
                return hit[1]
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or data.get("sport") != sport or data.get("date") != day:
            return None
        if not isinstance(data.get("events"), dict):
            return None
        with _LOCK:
            _CACHE[str(path)] = (stamp, data)
            while len(_CACHE) > 128:
                _CACHE.pop(next(iter(_CACHE)))
        return data
    except (OSError, ValueError, TypeError):
        return None


def record_response(sport, day, payload, source, *, observed_at=None):
    manifest = source_manifest(sport, payload, day)
    if not manifest.get("verified"):
        return 0
    observed = datetime.now(timezone.utc).timestamp() if observed_at is None else float(observed_at)
    events = {item["id"]: {
        "start": item["start"], "home": item["home"], "away": item["away"],
        "date": day, "observed_at": observed,
    } for item in manifest["fixtures"]}
    if not events:
        return 0
    path = _path(sport, day)
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            prior = _load(sport, day) or {}
            merged = dict(prior.get("events") or {})
            try:
                fallback = datetime.fromisoformat(prior["fetched_at"]).timestamp()
            except (ValueError, TypeError, KeyError):
                fallback = 0
            for identity, item in events.items():
                old = merged.get(identity) or {}
                if float(old.get("observed_at", fallback)) <= observed:
                    merged[identity] = item
            data = {"sport": sport, "date": day, "source": source,
                    "fetched_at": datetime.now(timezone.utc).isoformat(), "events": merged}
            temporary = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps(data))
            temporary.replace(path)
            _CACHE.pop(str(path), None)
    return len(events)


def get_start(sport, identity, day, home, away):
    data = _load(sport, str(day)[:10])
    if not data:
        return None
    raw = re.sub(r"^" + re.escape(sport) + r"[:_-]", "", str(identity or ""), flags=re.I)
    # Soccer adds the league to its game ID. Do not guess a small local sequence.
    tail = raw.rsplit("_", 1)[-1]
    key = sport + ":" + tail if tail.isdigit() and len(tail) >= 6 else sport + ":" + raw
    item = data["events"].get(key)
    if item is None and not raw.isdigit() and not (tail.isdigit() and len(tail) >= 6):
        matches = [candidate for candidate in data["events"].values() if isinstance(candidate, dict)
                   and (_name(home), _name(away)) == (_name(candidate.get("home")), _name(candidate.get("away")))]
        item = matches[0] if len(matches) == 1 else None
    if not isinstance(item, dict):
        return None
    if (_name(home), _name(away)) != (_name(item.get("home")), _name(item.get("away"))):
        return None
    try:
        start = datetime.fromisoformat(str(item["start"]).replace("Z", "+00:00"))
        if start.tzinfo is None or start.astimezone(ET).date().isoformat() != str(day)[:10]:
            return None
        return start.isoformat()
    except (ValueError, TypeError, KeyError):
        return None


def observe_scoreboard(url, payload, *, observed_at=None):
    """Observe an existing collector response; no extra network request."""
    parsed = urlsplit(url)
    if parsed.hostname not in {"site.api.espn.com", "site.web.api.espn.com"}:
        return
    sport = next((name for name, path in _SCOREBOARDS.items()
                  if parsed.path == f"/apis/site/v2/sports/{path}/scoreboard"), None)
    if sport is None or not isinstance(payload, dict):
        return
    days = set()
    for event in payload.get("events") or []:
        for comp in event.get("competitions") or []:
            try:
                stamp = datetime.fromisoformat(str(comp.get("date") or event.get("date")).replace("Z", "+00:00"))
                if stamp.tzinfo is not None:
                    days.add(stamp.astimezone(ET).date().isoformat())
            except (ValueError, TypeError):
                continue
    for day in sorted(days)[:64]:
        record_response(sport, day, payload, url, observed_at=observed_at)


def warm_saved_quotes(database, sport, *, max_requests=32, fetch=None, today=None):
    """Explicit maintenance call, never invoked by a customer/report request."""
    if sport not in _SCOREBOARDS:
        return {"sport": sport, "requests": 0, "remaining_dates": 0}
    today = today or datetime.now(ET).date()
    first = f"{today.year if today.month >= 7 else today.year-1}-07-01" if sport in {
        "NBA", "NHL", "NFL", "NCAAF", "NCAAB", "NCAAW", "SOCCER"
    } else f"{today.year}-01-01"
    pending = defaultdict(list)
    with sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "price_snapshots" not in tables:
            return {"sport": sport, "requests": 0, "remaining_dates": 0}
        rows = conn.execute(
            "SELECT DISTINCT p.game_id,substr(p.game_date,1,10),p.home_team_id,p.away_team_id "
            "FROM predictions p JOIN price_snapshots q ON q.game_id=p.game_id AND q.sport=p.sport "
            "WHERE p.sport=? AND p.game_date>=? AND p.game_date<?",
            (sport, first, today.isoformat()),
        ).fetchall()
    for identity, day, home, away in rows:
        if get_start(sport, identity, day, home, away) is None:
            pending[day].append((identity, home, away))
    if fetch is None:
        import requests
        def fetch(url):
            response = requests.get(url, timeout=12, headers={"User-Agent": "PredictionLab/1.0", "Accept": "application/json"})
            response.raise_for_status()
            return response.json()
    calls, failures = 0, 0
    days = sorted(pending, reverse=True)
    while days and calls < max_requests:
        chunk = [days.pop(0)]
        while days and (datetime.fromisoformat(chunk[0]) - datetime.fromisoformat(days[0])).days < 28:
            chunk.append(days.pop(0))
        dates = chunk[0].replace("-", "") if len(chunk) == 1 else (
            min(chunk).replace("-", "") + "-" + max(chunk).replace("-", ""))
        params = {"dates": dates, "limit": 1000}
        if sport in {"NCAAB", "NCAAW", "NCAAF"}:
            params["groups"] = 80 if sport == "NCAAF" else 50
        base = "https://site.api.espn.com/apis/site/v2/sports/" + _SCOREBOARDS[sport] + "/scoreboard"
        url = base + "?" + urlencode(params)
        calls += 1
        try:
            data = fetch(url)
            for day in chunk:
                record_response(sport, day, data, url)
        except Exception:
            failures += 1
        # Range responses may be capped/unsupported. Only unresolved dates get a daily retry.
        for day in chunk:
            missing = any(get_start(sport, identity, day, home, away) is None
                          for identity, home, away in pending[day])
            if not missing or calls >= max_requests:
                continue
            daily = base.replace("site.api.", "site.web.api.") + "?" + urlencode(dict(params, dates=day.replace("-", "")))
            calls += 1
            try:
                record_response(sport, day, fetch(daily), daily)
            except Exception:
                failures += 1
    remaining = sum(any(get_start(sport, identity, day, home, away) is None
                        for identity, home, away in values) for day, values in pending.items())
    return {"sport": sport, "requests": calls, "failed_requests": failures,
            "dates_checked": len(pending), "remaining_dates": remaining}
