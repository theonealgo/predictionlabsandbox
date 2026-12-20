"""Response-only soccer labels; use the existing draw rule and forecasts."""
import re


def stamp_payload(payload, stamp):
    if not isinstance(payload, dict):
        return payload
    original = payload.get("cards") or []
    cards = [stamp(card) for card in original]
    if all(before is after for before, after in zip(original, cards)):
        return payload
    return dict(payload, cards=cards)


def _key(card):
    html = card.get("html") or ""
    game = re.search(r'data-game-id="([^"]+)"', html)
    day = re.search(r'data-date="([^"]+)"', html)
    return (game[1] if game else "", str(card.get("date") or (day[1] if day else ""))[:10])


def stamp_page(page, stamp, published=None):
    if not page or "data-pick-card" not in page:
        return page
    known = set()
    for card in (published or {}).get("cards") or []:
        marked = stamp(card)
        key = _key(card)
        if all(key) and 'data-soccer-draw-pick="1"' in (marked.get("html") or ""):
            known.add(key)
    parts = re.split(r"(?=<div\b[^>]*\bdata-pick-card\b)", page, flags=re.I)
    output = [parts[0]]
    for part in parts[1:]:
        fixed = stamp({"html": part})["html"]
        if _key({"html": part}) in known and "pl-free-card" in part and ">Draw</span>" not in fixed:
            fixed, added = re.subn(
                r'(<div\b[^>]*class="matchup-at[^"]*"[^>]*>)(.*?)(</div>)',
                r'\1\2 <span class="pl-v2-draw-dot is-pick" style="color:#1d4ed8;font-weight:800">Draw</span>\3',
                fixed, count=1, flags=re.I | re.S,
            )
            if added and 'data-soccer-draw-pick="1"' not in fixed:
                fixed = re.sub(
                    r'(<div\b[^>]*\bdata-pick-card\b[^>]*)(>)',
                    r'\1 data-soccer-draw-pick="1"\2', fixed, count=1,
                )
        output.append(fixed)
    return "".join(output)


def install(app):
    from flask import request

    def label_soccer_draws(response):
        if (response.status_code != 200 or response.mimetype != "text/html"
                or response.headers.get("Content-Encoding")
                or not re.fullmatch(r"/(?:classic/)?soccer-(?:picks|predictions)/?", request.path)):
            return response
        from web_api import _stamp_soccer_level_draw, _saved_cards
        original = response.get_data(as_text=True)
        saved = _saved_cards("soccer-picks", "member")
        fixed = stamp_page(original, _stamp_soccer_level_draw, saved[1] if saved else None)
        if fixed != original:
            response.set_data(fixed)
        return response
    app.after_request_funcs.setdefault(None, []).insert(0, label_soccer_draws)
