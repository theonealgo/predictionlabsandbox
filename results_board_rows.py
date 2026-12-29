"""Amend existing result cards only; never add a separate results report."""
from html import escape, unescape
from datetime import date, timedelta
import re

from html_blocks import blocks

LINE_MODELS = (
    ("Spread", "Prediction Lab", "Prediction Lab Spread"),
    ("Spread", "XSharp", "XSharp Spread"),
    ("Total", "Prediction Lab", "Prediction Lab Over/Under"),
    ("Total", "XSharp", "XSharp Over/Under"),
)
TEAM_MARKETS = {"NFL", "NBA", "NHL", "MLB", "NCAAF", "NCAAB", "NCAAW", "WNBA", "CFL", "SOCCER"}


def _classes(attrs):
    return set(str(attrs.get("class") or "").split())


def _text(source):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", source)).split())


def _label(source, names):
    found = blocks(source, lambda tag, attrs: bool(_classes(attrs) & names))
    return _text(source[found[0].opening_end:found[0].end]) if found else ""


def _model_key(label):
    name = re.sub(r"[^a-z0-9]", "", label.lower())
    aliases = {"sharpconsensus": "Market Consensus", "marketconsensus": "Market Consensus",
               "grinder2": "Grinder2", "takedown": "Takedown", "edge": "Edge",
               "xsharp": "XSharp", "efficiency": "Efficiency"}
    if name in aliases:
        return "Moneyline", aliases[name]
    for market, model, title in LINE_MODELS:
        if name == re.sub(r"[^a-z0-9]", "", title.lower()):
            return market, model
    return None


def _roi(row):
    priced = int(row.get("units_risked") or 0)
    graded = int(row.get("graded") or 0)
    reason = row.get("reason") or (
        f"{priced} priced outcomes; unpriced outcomes are excluded from ROI."
    )
    if row.get("roi_pct") is not None and priced:
        value = f"ROI {float(row['roi_pct']):+.2f}% · {priced} priced"
    else:
        value = "ROI N/A · no verified price" if graded else "ROI N/A · inputs unavailable"
    return (f'<div class="daily-rec" data-recorded-roi="1" data-priced-count="{priced}" '
            f'title="{escape(reason, quote=True)}">{escape(value)}</div>')


def _replace(source, edits):
    for start, end, value in sorted(edits, reverse=True):
        source = source[:start] + value + source[end:]
    return source


def _record(row):
    if not row.get("graded"):
        return "N/A", "No saved forecast/line"
    wins, losses, pushes = (int(row.get(key) or 0) for key in ("wins", "losses", "pushes"))
    decided = wins + losses
    pct = f"{100 * wins / decided:.1f}%" if decided else "—"
    return pct, f"{wins}-{losses}" + (f"-{pushes}" if pushes else "")


def _decorate(card, row, *, replace_record=False):
    edits = []
    recs = blocks(card, lambda tag, attrs: bool(_classes(attrs) & {"daily-rec", "model-rec", "rec"}))
    original_record = None
    for item in recs:
        text = _text(card[item.opening_end:item.end])
        if item.attrs.get("data-recorded-roi") or re.match(r"^(?:Book |Market )?ROI\b", text, re.I):
            edits.append((item.start, item.end, ""))
        elif original_record is None:
            original_record = item
    if original_record and not replace_record:
        match = re.search(r"(\d+)\s*-\s*(\d+)", _text(card[original_record.opening_end:original_record.end]))
        if match and int(match[1]) + int(match[2]) > 0 and (int(row.get("wins") or 0) > int(match[1])
                      or int(row.get("losses") or 0) > int(match[2])):
            row = dict(row, roi_pct=None, units_risked=0,
                       reason="Price coverage does not match this displayed record.")
            # Do not turn a differently scoped return into a claim about this record.
            row["scope_mismatch"] = True
    # Keep already-published records. Only fill a genuinely empty model slot.
    if original_record and row.get("graded"):
        current = _text(card[original_record.opening_end:original_record.end])
        match = re.search(r"(\d+)\s*-\s*(\d+)", current)
        if replace_record or not match or int(match[1]) + int(match[2]) == 0:
            pct, record = _record(row)
            edits.append((original_record.opening_end, card.rfind("</", original_record.start, original_record.end), escape(record)))
            acc = blocks(card, lambda tag, attrs: bool(_classes(attrs) & {"daily-acc", "model-acc", "acc"}))
            if acc:
                item = acc[0]
                edits.append((item.opening_end, card.rfind("</", item.start, item.end), pct))
    closing = card.rfind("</")
    roi = _roi(row)
    if row.get("scope_mismatch"):
        roi = roi.replace("no verified price", "record scope differs").replace("inputs unavailable", "record scope differs")
    edits.append((closing, closing, roi))
    return _replace(card, edits)


def _new_card(market, model, title, row):
    pct, record = _record(row)
    return (
        '<div class="daily-tally-card" data-model-market="' + market + '" data-model-name="' + model + '">'
        '<div class="daily-model">' + title + '</div>'
        '<div class="daily-acc">' + pct + '</div><div class="daily-rec">' + record + '</div>'
        + _roi(row) + '</div>'
    )


def decorate_region(source, rows, *, include_markets):
    cards = blocks(source, lambda tag, attrs: bool(_classes(attrs) & {"daily-tally-card", "model-card", "tally-card"}))
    edits, present, market_cards = [], set(), []
    for card in cards:
        html = source[card.start:card.end]
        key = _model_key(_label(html, {"daily-model", "model-label", "mlabel"}))
        if key is None or key not in rows:
            continue
        present.add(key)
        if key[0] != "Moneyline":
            market_cards.append(card)
        edits.append((card.start, card.end, _decorate(
            html, rows[key], replace_record=key[0] != "Moneyline",
        )))
    missing = [(market, model, title) for market, model, title in LINE_MODELS if (market, model) not in present]
    if include_markets and missing:
        fresh = "".join(_new_card(market, model, title, rows.get((market, model)) or {})
                        for market, model, title in missing)
        container = None
        if market_cards:
            containers = blocks(source, lambda tag, attrs: tag in ("div", "section"))
            options = [b for b in containers if b.start < min(c.start for c in market_cards)
                       and b.end > max(c.end for c in market_cards)]
            if options:
                container = min(options, key=lambda b: b.end - b.start)
        if container:
            at = source.rfind("</", container.start, container.end)
            edits.append((at, at, fresh))
        else:
            at = source.rfind("</")
            edits.append((at, at, '<div class="daily-tally-grid" data-model-markets="1" '
                          'style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px">'
                          + fresh + '</div>'))
    return _replace(source, edits)


def reconcile_summary(source, data):
    """Preserve the summary's model labels and layout; replace stale returns."""
    edits = []
    for grid in blocks(source, lambda tag, attrs: tag == "div" and "roi-grid" in _classes(attrs)):
        html = source[grid.start:grid.end]
        divs = blocks(html, lambda tag, attrs: tag == "div")
        cards = [item for item in divs if item.start > 0 and not any(
            0 < other.start < item.start and other.end >= item.end for other in divs)]
        for card in cards:
            part = html[card.start:card.end]
            nodes = blocks(part, lambda tag, attrs: tag == "div")
            leaves = [item for item in nodes if not any(
                item.start < other.start and other.end < item.end for other in nodes)]
            labels = { _text(part[item.opening_end:part.rfind("</", item.start, item.end)]): item
                       for item in leaves }
            market = next((kind for label, kind in (
                ("Moneyline", "Moneyline"), ("Spread", "Spread"), ("Total (O/U)", "Total")
            ) if label in labels), None)
            model_label = next((label for label in labels if label.startswith("Model:")), None)
            if not market or not model_label:
                continue
            model_text = model_label.removeprefix("Model:").strip()
            split = re.fullmatch(r"7 Days (.*?)\s*·\s*Season (.*)", model_text)
            selected = {"7 Days": split[1], "Season": split[2]} if split else {
                "7 Days": model_text, "Season": model_text}
            changes = []
            for title, window in (("7 Days", "Last 7 Days"), ("Season", "Season")):
                label = labels.get(title)
                if label is None:
                    continue
                parents = [item for item in nodes if item.start < label.start and item.end > label.end]
                if not parents:
                    continue
                parent = min(parents, key=lambda item: item.end - item.start)
                fields = [item for item in leaves if parent.start < item.start and item.end < parent.end]
                if len(fields) != 3:
                    continue
                name = selected[title]
                if market == "Moneyline":
                    name = (_model_key(name) or (None, None))[1]
                row = (data.get(window) or {}).get((market, name))
                if row is None:
                    continue
                value = f"{row['roi_pct']:+.2f}%" if row.get("roi_pct") is not None else "N/A"
                detail = row.get("reason") or (
                    f"{row['wins']}-{row['losses']}-{row['pushes']}, "
                    f"{row['units_won']:+.2f}u ({row['units_risked']} priced / {row['graded']} graded)")
                for field, text in ((fields[1], value), (fields[2], detail)):
                    changes.append((field.opening_end, part.rfind("</", field.start, field.end), escape(text)))
            if changes:
                edits.append((grid.start + card.start, grid.start + card.end, _replace(part, changes)))
    for paragraph in blocks(source, lambda tag, attrs: tag == "p"):
        text = _text(source[paragraph.opening_end:paragraph.end])
        if text.startswith("Percentages are win rate") and "flat-unit profit" in text:
            edits.append((paragraph.opening_end, source.rfind("</", paragraph.start, paragraph.end),
                          "ROI uses recorded pregame prices. Unpriced outcomes are excluded from returns."))
    return _replace(source, edits)


def regions(source):
    """Existing board spans and their intended window; no table/template copies."""
    candidates = blocks(source, lambda tag, attrs: tag in ("div", "section", "h2", "h3"))
    found = []
    for block in candidates:
        if not (_classes(block.attrs) & {"daily-tally", "tally", "picks-recent-col"}):
            continue
        html = source[block.start:block.end]
        heading = re.search(r"<h[23]\b[^>]*>(.*?)</h[23]>", html, re.I | re.S)
        text = _text(heading[1]) if heading else ""
        if re.search(r"last\s+night", text, re.I):
            found.append((block, "Last Night", text, True))
        elif re.search(r"(?:last|past)\s+7", text, re.I):
            found.append((block, "Last 7 Days", text, True))
        elif re.search(r"(?:last|past)\s+30", text, re.I):
            found.append((block, "Last 30 Days", text, False))
    for heading in candidates:
        if heading.tag not in ("h2", "h3"):
            continue
        text = _text(source[heading.opening_end:heading.end])
        if not re.match(r"Season Performance\b", text, re.I):
            continue
        parents = [b for b in candidates if b.tag in ("div", "section")
                   and b.start < heading.start and b.end >= heading.end]
        if parents:
            parent = min(parents, key=lambda b: b.end - b.start)
            found.append((parent, "Season", text, True))
    for block in candidates:
        if "model-grid" in _classes(block.attrs) and not any(
                parent.start <= block.start and parent.end >= block.end for parent, *_ in found):
            found.append((block, "Season", "Moneyline Accuracy by Model", False))
    return found


def visible_ranges(source, today, season):
    """Use displayed dates, including quiet-night and dated results pages."""
    end = today - timedelta(days=1)
    output = {"Last Night": (end, end), "Last 7 Days": (end - timedelta(days=6), end),
              "Season": season}
    for _, window, heading, _ in regions(source):
        dates = re.findall(r"\d{4}-\d{2}-\d{2}", heading)
        try:
            if window == "Last Night" and dates:
                day = date.fromisoformat(dates[-1])
                output[window] = day, day
            elif window == "Last 7 Days" and dates:
                last = date.fromisoformat(dates[-1])
                first = date.fromisoformat(dates[0]) if len(dates) > 1 else last - timedelta(days=6)
                output[window] = first, last
            elif window == "Last 30 Days":
                last = date.fromisoformat(dates[-1]) if dates else end
                output[window] = last - timedelta(days=29), last
        except ValueError:
            continue
    return output


def decorate_recent(source, rows):
    edits = []
    elements = blocks(source, lambda tag, attrs: tag in ("h4", "table"))
    for table in elements:
        if table.tag != "table":
            continue
        headings = [item for item in elements if item.tag == "h4" and item.end <= table.start]
        if not headings:
            continue
        name = _text(source[headings[-1].opening_end:headings[-1].end]).lower()
        market = "Moneyline" if name == "moneyline" else "Spread" if name == "spread" else "Total" if name in {"total", "totals"} else None
        if market is None:
            continue
        html = source[table.start:table.end]
        for tr in blocks(html, lambda tag, attrs: tag == "tr"):
            row_html = html[tr.start:tr.end]
            labels = blocks(row_html, lambda tag, attrs: tag == "th")
            values = blocks(row_html, lambda tag, attrs: tag == "td")
            if not labels or not values:
                continue
            label = _text(row_html[labels[0].opening_end:labels[0].end])
            model = label if market != "Moneyline" else (_model_key(label) or (None, None))[1]
            if model == "PredictionLab":
                model = "Prediction Lab"
            row = rows.get((market, model))
            if row is None:
                continue
            td = values[0]
            value = row_html[td.opening_end:row_html.rfind("</", td.start, td.end)]
            old = blocks(value, lambda tag, attrs: attrs.get("data-recorded-roi") == "1")
            value = _replace(value, [(item.start, item.end, "") for item in old])
            text = _text(value)
            match = re.search(r"(\d+)\s*-\s*(\d+)", text)
            if row.get("graded") and (market != "Moneyline" or not match or int(match[1]) + int(match[2]) == 0):
                pct, record = _record(row)
                value = pct + " · " + record
            priced = row
            if market == "Moneyline" and match and int(match[1]) + int(match[2]) > 0 and (
                    row.get("wins", 0) > int(match[1]) or row.get("losses", 0) > int(match[2])):
                priced = dict(row, roi_pct=None, units_risked=0,
                              reason="Price coverage does not match this displayed record.")
            at = table.start + tr.start
            edits.append((at + td.opening_end, at + row_html.rfind("</", td.start, td.end), value + _roi(priced)))
    return _replace(source, edits)


def enrich_existing_boards(source, sport, data):
    edits = []
    for region, window, heading, include_markets in regions(source):
        html = source[region.start:region.end]
        rows = data.get(window) or {}
        if not rows:
            continue
        if "picks-recent-col" in _classes(region.attrs):
            fixed = decorate_recent(html, rows)
        else:
            fixed = decorate_region(html, rows, include_markets=include_markets and sport in TEAM_MARKETS)
        edits.append((region.start, region.end, fixed))
    return reconcile_summary(_replace(source, edits), data)
