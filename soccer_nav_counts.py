"""Read-only fixture counts for the existing shared soccer navigation."""
from datetime import date, timedelta
from html import unescape
import re
from soccer_league_catalog import SOCCER_LEAGUE_ENDPOINTS, soccer_espn_slug

_PL_PROJ_RE = re.compile(
    r'proj-model pl">Prediction Lab</span>\s*<span class="proj-val">([^<]*)</span>',
    re.I,
)


def _level_projected_score(text):
    """True when the Prediction Lab projected score is the same on both sides."""
    parts = re.split(r"\s+[–—-]\s+", text or "", maxsplit=1)
    if len(parts) != 2:
        return False

    def goal(side):
        match = re.search(r"(\d+(?:\.\d+)?)\s*$", side)
        return float(match.group(1)) if match else None

    away, home = goal(parts[0]), goal(parts[1])
    return away is not None and home is not None and abs(away - home) < 1e-6


def _is_draw_card(html):
    if 'data-soccer-draw-pick="1"' in (html or ""):
        return True
    match = _PL_PROJ_RE.search(html or "")
    return bool(match and _level_projected_score(match.group(1)))


def counts(payload, day):
    today = date.fromisoformat(day)
    tomorrow = today+timedelta(days=1)
    buckets = {str(today): {}, str(tomorrow): {}}
    draws = {str(today): 0, str(tomorrow): 0}
    names = {slug: name for name, slug in SOCCER_LEAGUE_ENDPOINTS.items()}
    seen = set()
    for card in (payload or {}).get("cards") or []:
        html = card.get("html") or ""
        match = re.search(r'data-league=["\']([^"\']*)', html)
        if not match:
            continue
        label = unescape(match.group(1))
        league = names.get(soccer_espn_slug(label))
        if not league:
            continue
        when = str(card.get("date") or "")[:10]
        if when not in buckets:
            continue
        identity = re.search(r'data-game-id=["\']([^"\']+)', html)
        key = (when, league, identity.group(1) if identity else
               (card.get("away"), card.get("home"), html))
        if key in seen:
            continue
        seen.add(key)
        buckets[when][league] = buckets[when].get(league, 0)+1
        if _is_draw_card(html):
            draws[when] += 1
    return {"today": buckets[str(today)], "tomorrow": buckets[str(tomorrow)],
            "draws_today": draws[str(today)], "draws_tomorrow": draws[str(tomorrow)],
            "today_date": str(today), "tomorrow_date": str(tomorrow),
            "available": payload is not None}
