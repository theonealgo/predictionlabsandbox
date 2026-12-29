"""Schedule identity checks only: no network, predictions, grading, or UI changes."""
from collections import Counter
from datetime import datetime
from html import unescape
import re
import unicodedata
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
TEAM_SPORTS = {"NFL", "NBA", "NHL", "MLB", "WNBA", "CFL", "NCAAB", "NCAAW", "NCAAF"}
SPORTS = TEAM_SPORTS | {"SOCCER", "TENNIS", "UFC", "GOLF"}


def _stamp(value):
    try:
        value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return value if value.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _name(value):
    value = unicodedata.normalize("NFKD", unescape(str(value or ""))).casefold()
    return re.sub(r"[^a-z0-9]", "", value)


def canonical_id(sport, value):
    value = unescape(str(value or "")).strip()
    if not value:
        return ""
    value = re.sub(r"^" + re.escape(sport) + r"[:_-]", "", value, flags=re.I)
    return f"{sport}:{value}"


def _status(event, comp):
    data = (comp.get("status") or event.get("status") or {}).get("type") or {}
    name = str(data.get("name") or "").upper()
    if "CANCEL" in name:
        return "cancelled"
    if "POSTPON" in name:
        return "postponed"
    if data.get("completed") or data.get("state") == "post":
        return "final"
    return "live" if data.get("state") == "in" else "scheduled"


def _participants(comp):
    people = comp.get("competitors") or []
    if len(people) < 2:
        return "", "", []
    home = next((p for p in people if p.get("homeAway") == "home"), people[0])
    away = next((p for p in people if p.get("homeAway") == "away"), people[1])

    def data(person):
        return person.get("team") or person.get("athlete") or person

    def name(person):
        item = data(person)
        return str(item.get("displayName") or item.get("fullName") or "")

    return name(home), name(away), [str(data(p).get("id") or p.get("id") or "") for p in (home, away)]


def _source_manifest(sport, payload, day, *, scope=None):
    """Normalize one complete provider response; an invalid response is not zero."""
    sport = sport.upper()
    result = {
        "sport": sport, "date": day, "scope": scope,
        "unit": {"TENNIS": "matches", "UFC": "bouts", "GOLF": "tournaments"}.get(sport, "fixtures"),
        "verified": sport in SPORTS, "fixtures": [], "status_counts": {}, "excluded_scope": 0,
    }
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        return {**result, "verified": False, "reason": "Provider response has no valid event list."}
    fixtures = {}
    for event in payload["events"]:
        if not isinstance(event, dict):
            result["verified"] = False
            continue
        if sport == "SOCCER":
            from soccer_league_catalog import SOCCER_LEAGUE_NUMERIC_IDS
            match = re.search(r"~l:(\d+)", str(event.get("uid") or ""))
            league = match[1] if match else str(event.get("league_id") or "")
            if not league:
                leagues = payload.get("leagues") or []
                league = str(leagues[0].get("id") or "") if len(leagues) == 1 else ""
            if not league:
                result["verified"] = False
                continue
            if league not in SOCCER_LEAGUE_NUMERIC_IDS:
                result["excluded_scope"] += 1
                continue
        if sport == "GOLF":
            start, end = _stamp(event.get("date")), _stamp(event.get("endDate"))
            if not start or not end or not event.get("id"):
                result["verified"] = False
                continue
            if not start.astimezone(ET).date().isoformat() <= day <= end.astimezone(ET).date().isoformat():
                continue
            competitions = event.get("competitions") or []
            item = {
                "id": canonical_id(sport, event["id"]), "date": day, "home": "", "away": "",
                "start": start.isoformat(), "status": _status(event, {}),
                "name": str(event.get("name") or ""),
                "field_count": len((competitions[0] if competitions else {}).get("competitors") or []),
            }
            fixtures[item["id"]] = item
            continue
        competitions = list(event.get("competitions") or [])
        if sport == "TENNIS":
            if not isinstance(event.get("groupings"), list):
                result["verified"] = False
                continue
            competitions = []
            for group in event.get("groupings") or []:
                info = group.get("grouping") or {}
                label = f"{info.get('displayName', '')} {info.get('slug', '')}".lower()
                if "single" in label and "double" not in label:
                    competitions.extend(group.get("competitions") or [])
        if not competitions and sport != "TENNIS":
            result["verified"] = False
        for comp in competitions:
            if not isinstance(comp, dict):
                result["verified"] = False
                continue
            home, away, participant_ids = _participants(comp)
            if sport == "TENNIS":
                kind = comp.get("circuit") or comp.get("type") or {}
                if "double" in f"{kind.get('text', '')} {kind.get('slug', '')}".lower():
                    continue
                if any(name.upper() == "TBD" for name in (home, away)):
                    result["excluded_scope"] += 1
                    continue
            start = _stamp(comp.get("date") or comp.get("startDate") or event.get("date"))
            identity = comp.get("id") or (event.get("id") if len(competitions) == 1 else None)
            if not start or not identity or not home or not away:
                result["verified"] = False
                continue
            when = start.astimezone(ET).date().isoformat()
            if when != day:
                continue
            item = {
                "id": canonical_id(sport, identity), "date": when, "home": home, "away": away,
                "participant_ids": participant_ids, "start": start.isoformat(),
                "status": _status(event, comp),
            }
            old = fixtures.get(item["id"])
            if old and (old["home"], old["away"], old["start"]) != (home, away, item["start"]):
                result["verified"] = False
            fixtures[item["id"]] = item
    result["fixtures"] = list(fixtures.values())
    result["status_counts"] = dict(Counter(item["status"] for item in fixtures.values()))
    if not result["verified"]:
        result["reason"] = "Some provider events lack trustworthy identities, scope, or start times."
    return result


def source_manifest(sport, payload, day, *, scope=None):
    try:
        return _source_manifest(sport, payload, day, scope=scope)
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return {
            "sport": str(sport).upper(), "date": day, "scope": scope,
            "unit": {"TENNIS": "matches", "UFC": "bouts", "GOLF": "tournaments"}.get(str(sport).upper(), "fixtures"),
            "verified": False, "fixtures": [], "status_counts": {}, "excluded_scope": 0,
            "reason": "Provider event metadata is malformed; the schedule is unverified.",
        }


def _attr(html, attribute):
    match = re.search(r"\b" + re.escape(attribute) + r"""=["']([^"']*)["']""", html or "", re.I)
    return unescape(match[1]) if match else ""


def card_identity(card, sport):
    return canonical_id(sport, card.get("game_id") or card.get("id") or _attr(card.get("html"), "data-game-id"))


def official_cfl_manifest(rounds, day):
    """Use the same official rounds/squad fields as the existing CFL collector."""
    if not isinstance(rounds, list):
        return source_manifest("CFL", None, day)
    events = []
    for row in rounds:
        if not isinstance(row, dict) or not isinstance(row.get("tournaments", []), list):
            return source_manifest("CFL", None, day)
        for game in row.get("tournaments") or []:
            if not isinstance(game, dict):
                return source_manifest("CFL", None, day)
            home, away = game.get("homeSquad") or {}, game.get("awaySquad") or {}
            if any(str(side.get("name") or "").upper() == "TBD" for side in (home, away)):
                continue
            status = str(game.get("status") or "scheduled").lower()
            comp = {
                "id": game.get("cflId") or game.get("id"), "date": game.get("date"),
                "status": {"type": {
                    "name": status.upper(),
                    "state": "post" if status in {"complete", "final", "closed"} else "pre",
                }},
                "competitors": [
                    {"homeAway": "home", "team": {"displayName": home.get("name")}},
                    {"homeAway": "away", "team": {"displayName": away.get("name")}},
                ],
            }
            events.append({"competitions": [comp]})
    return source_manifest("CFL", {"events": events}, day, scope="cfl-official")


def reconcile(manifest, cards):
    """Compare one day's eligible fixture IDs; never infer completeness by count."""
    if not manifest.get("verified"):
        return {"state": "unverified", "expected": None, "missing_ids": [], "duplicate_ids": [],
                "reason": manifest.get("reason") or "No verified schedule manifest is available."}
    sport, day = manifest["sport"], manifest["date"]
    all_fixtures = {item["id"]: item for item in manifest["fixtures"]}
    expected = {key: item for key, item in all_fixtures.items()
                if item["status"] in ("scheduled", "live")}
    pairs = {}
    for key, item in expected.items():
        pair = (_name(item["home"]), _name(item["away"]))
        pairs.setdefault(pair, []).append(key)
    delivered = []
    extras = []
    for card in cards or []:
        if not isinstance(card, dict):
            extras.append("invalid-card")
            continue
        html = card.get("html") or ""
        date = str(card.get("date") or _attr(html, "data-date") or "")[:10]
        if date != day or card.get("isFinal"):
            continue
        key = card_identity(card, sport)
        if key in all_fixtures and key not in expected:
            continue
        if key not in expected:
            # Custom local schedule IDs can match only an exact, unique pairing.
            raw = key.split(":", 1)[-1]
            pair = (_name(card.get("home") or _attr(html, "data-home")),
                    _name(card.get("away") or _attr(html, "data-away")))
            matches = pairs.get(pair, [])
            if not raw.isdigit() and len(matches) == 1:
                key = matches[0]
            else:
                extras.append(key or "missing-identity")
                continue
        delivered.append(key)
    counts = Counter(delivered)
    missing = sorted(set(expected) - counts.keys())
    duplicates = sorted(key for key, count in counts.items() if count > 1)
    return {"state": "incomplete" if missing or duplicates or extras else "complete",
            "expected": len(expected), "delivered": len(counts), "missing_ids": missing,
            "duplicate_ids": duplicates, "unexpected_ids": sorted(extras)}
