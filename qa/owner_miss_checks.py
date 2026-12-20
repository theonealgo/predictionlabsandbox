"""Owner misses — checker only.

Each check looks for the same miss on every sport that can have it.
Nothing here changes a page.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

QA_DIR = Path(__file__).resolve().parent
ROOT = QA_DIR.parent

TEAM_SPORTS = (
    "NBA", "NHL", "NFL", "MLB", "NCAAB", "NCAAW", "NCAAF", "WNBA", "CFL", "SOCCER",
)
# Shared pick face. Tennis, golf, and UFC keep their own cards.
PICK_FACE_SPORTS = TEAM_SPORTS
COLLEGE_SPORTS = ("NCAAB", "NCAAW", "NCAAF")
FEATURED_IN_SEASON = ("NBA", "NHL", "MLB", "NFL", "SOCCER", "NCAAB", "NCAAF")
RESULTS_WINDOWS = (
    ("Last Night", r"Last Night"),
    ("Last 7", r"Last 7 Days"),
    ("Season", r"Season Performance"),
)
SPREAD_TOTAL_LABELS = (
    ("Prediction Lab spread", re.compile(r"Prediction Lab\s+Spread", re.I)),
    ("XSharp spread", re.compile(r"XSharp\s+Spread", re.I)),
    ("Prediction Lab total", re.compile(r"Prediction Lab\s+(?:Over/Under|Total)", re.I)),
    ("XSharp total", re.compile(r"XSharp\s+(?:Over/Under|Total)", re.I)),
)
V2_MARKS = ("nba-pick-v2", "nhl-pick-v2", "pl-pick-v2")
BLOG_LEAK = re.compile(
    r"win probability|sharp consensus|projected score|projected total|"
    r"leans?\s+.{0,60}?\d+(?:\.\d+)?\s*%",
    re.I,
)
H2H_VALUE = re.compile(
    r"H2H Last 10\s*</(?:span|div)>\s*<(?:span|div)[^>]*>\s*([^<]+)",
    re.I,
)
GAME_ID = re.compile(r'data-game-id="([^"]+)"')
TEAM_NAME = re.compile(r'class="team-name">\s*([^<]+?)\s*<', re.I)
RECORD_RE = re.compile(r">\s*(\d{1,3})-(\d{1,3})\s*(?:<|ⓘ)")
HEADING_RE = re.compile(r"<h[1-3][^>]*>([\s\S]*?)</h[1-3]>", re.I)


@dataclass
class Issue:
    label: str
    status: str
    message: str
    url: str = ""
    detail: str = ""


def project(scores_a, scores_b, totals, line, name_a, name_b):
    """Original formula: points scored / games, total = sum of averages, spread = difference.

    Over/under counts each game total against the XSharp line. A push is neither.
    """
    if not scores_a or not scores_b:
        return None
    avg_a = round(sum(scores_a) / len(scores_a) + 1e-9, 2)
    avg_b = round(sum(scores_b) / len(scores_b) + 1e-9, 2)
    diff = round(abs(avg_a - avg_b) + 1e-9, 2)
    if diff == 0:
        side, spread = "", "PK"
    elif avg_a > avg_b:
        side, spread = name_a, f"{name_a} -{diff:.2f}"
    else:
        side, spread = name_b, f"{name_b} -{diff:.2f}"
    over = under = None
    if line is not None:
        over = sum(1 for total in totals if total > line)
        under = sum(1 for total in totals if total < line)
    return {
        "avg_a": avg_a,
        "avg_b": avg_b,
        "total": round(avg_a + avg_b + 1e-9, 2),
        "diff": diff,
        "side": side,
        "spread": spread,
        "over": over,
        "under": under,
        "games": len(totals),
    }


def h2h_formula_issue(displayed: str, form: dict | None, meetings: dict | None, xs_line) -> str | None:
    """H2H Last 10 must match the last-10 meetings projection, not last-6 form and not the market line."""
    text = re.sub(r"\s+", " ", displayed or "").strip()
    if not text or text in {"—", "-", "–", "First meeting"}:
        return "H2H Last 10 is blank. It should show the last-10 meetings projection."
    shown = _parse_h2h(text)
    if shown is None:
        return f"H2H Last 10 {text!r} is not a projected total and spread."
    if meetings is None:
        return f"H2H Last 10 shows {text} but these teams have no stored meetings."
    if _same_projection(shown, meetings):
        if (
            shown.get("over") is not None
            and meetings.get("over") is not None
            and (shown["over"], shown["under"]) != (meetings["over"], meetings["under"])
        ):
            return (
                f"H2H over/under is {shown['over']}-{shown['under']} "
                f"but the last {meetings['games']} meetings are "
                f"{meetings['over']}-{meetings['under']} against the XSharp line."
            )
        return None
    bits = [f"displayed {text}"]
    if form:
        bits.append(
            f"last-6 form {form['total']:.2f} / {form['spread']}"
            + (f" / {form['over']}-{form['under']} Over" if form.get("over") is not None else "")
        )
    bits.append(
        f"last-10 H2H {meetings['total']:.2f} / {meetings['spread']}"
        + (f" / {meetings['over']}-{meetings['under']} Over" if meetings.get("over") is not None else "")
    )
    if xs_line is not None and abs(shown["total"] - float(xs_line)) < 0.011:
        bits.append(f"displayed total equals the XSharp line {xs_line}")
    if form and _same_projection(shown, form):
        bits.append("displayed value matches last-6 form, not the head-to-head meetings")
    return "H2H does not match the last-10 meetings formula. " + "; ".join(bits)


def _parse_h2h(text: str) -> dict | None:
    match = re.search(
        r"(\d+(?:\.\d+)?)\s*[·•|]\s*([A-Za-z0-9.'’\- ]+?)\s*-\s*(\d+(?:\.\d+)?)",
        text,
    )
    if not match:
        pk = re.search(r"(\d+(?:\.\d+)?)\s*[·•|]\s*PK\b", text, re.I)
        if not pk:
            return None
        total, side, diff = float(pk.group(1)), "", 0.0
    else:
        total = float(match.group(1))
        side = match.group(2).strip()
        diff = float(match.group(3))
    over = under = None
    rec = re.search(r"(\d+)\s*-\s*(\d+)\s*Over", text, re.I)
    if rec:
        over, under = int(rec.group(1)), int(rec.group(2))
    return {"total": total, "side": side, "diff": diff, "over": over, "under": under}


def _same_projection(shown: dict, bench: dict) -> bool:
    if abs(shown["total"] - bench["total"]) > 0.021:
        return False
    if abs(shown["diff"] - bench["diff"]) > 0.021:
        return False
    if bench["diff"] == 0:
        return True
    side = (shown.get("side") or "").lower()
    wanted = (bench.get("side") or "").lower()
    if not side or not wanted:
        return False
    return side == wanted or wanted.startswith(side) or side in wanted.split()


def full_college_names(keys) -> set[str]:
    norm = {str(key).strip().lower() for key in keys}
    full = set()
    for key in norm:
        words = key.split()
        if len(words) < 2:
            continue
        for i in range(1, len(words)):
            if " ".join(words[:i]) in norm:
                full.add(key)
                break
    return full


def college_name_issue(shown: str, keys) -> str | None:
    name = re.sub(r"\s+", " ", shown or "").strip().lower()
    if not name:
        return "team name under the logo is blank"
    full = full_college_names(keys)
    if name in full:
        return None
    known = {str(key).strip().lower() for key in keys}
    if name in known:
        return f"{shown.strip()} is the short name. The card should show the school and the team name."
    for key in full:
        if key.endswith(" " + name):
            return f"{shown.strip()} is not the school and the team name."
    return None


def featured_issues(sports: list[dict]) -> list[str]:
    featured = []
    for sport in sports or []:
        match = re.search(r"·\s*(\d+)", sport.get("statusText") or "")
        count = int(match.group(1)) if match else 0
        if sport.get("status") == "Today" or count > 0:
            featured.append(sport.get("key"))
    missing = []
    for sport in sports or []:
        key = sport.get("key")
        if key not in FEATURED_IN_SEASON:
            continue
        if sport.get("status") in ("Today", "In season") and key not in featured:
            missing.append(key)
    if not missing:
        return []
    return [
        "In-season sports missing from Featured (only sports with a game today are listed): "
        + ", ".join(missing)
    ]


def nfl_week_issue(dates: list[str], in_season: bool) -> str | None:
    if not in_season:
        return None
    uniq = sorted({str(day)[:10] for day in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(day)[:10])})
    if len(uniq) == 1:
        return (
            f"NFL picks show only {uniq[0]}. "
            "Monday, Thursday, and Sunday of the week should load."
        )
    return None


def pick_face_issue(sport: str, blobs: list[str]) -> str | None:
    if sport not in PICK_FACE_SPORTS:
        return None
    htmls = [html for html in blobs if html and "team-name" in html]
    if not htmls:
        return None
    old = sum(1 for html in htmls if not any(mark in html for mark in V2_MARKS))
    if old:
        return f"{sport} has {old} card(s) on the old face. Team sports use the shared pick face."
    return None


def soccer_draw_issue(blobs: list[str]) -> str | None:
    htmls = [html for html in blobs if html]
    if not htmls:
        return None
    if not any("draw-dot" in html or "data-soccer-draw-pick" in html for html in htmls):
        return "Soccer cards do not show the draw under the center (@ / VS)."
    missing = 0
    for html in htmls:
        if 'data-soccer-draw-pick="1"' not in html:
            continue
        if "draw-dot" not in html or not re.search(r"draw-dot[^\"']*is-pick", html):
            missing += 1
    if missing:
        return f"{missing} soccer draw pick(s) do not mark Draw under the center."
    return None


def dogs_underdog_color_issue(css: str) -> str | None:
    """Red underdog spread/puck-line text loses when a later dogs rule paints .dog blue."""
    red_at = css.find("is-dog-spread")
    blue = re.search(
        r"\.is-dogs-body[^{]*\.ml-num\.dog[^{]*\{[^}]*#1d4ed8",
        css,
        re.I | re.S,
    )
    if red_at < 0 or not blue:
        return None
    if "is-dog-spread" in css[blue.start():blue.end()]:
        return None
    later = css[blue.end():]
    if re.search(r"is-dog-spread[^{]*\.ml-num\.dog[^{]*\{[^}]*#b91c1c", later, re.I | re.S):
        return None
    if blue.start() > red_at:
        return (
            "Dogs spread and puck-line underdog picks are painted blue. "
            "The underdog on a spread or puck line should be red text."
        )
    return None


def props_out_of_season_issue(source: str) -> str | None:
    """Out-of-season sports must be a visible list above Back to predictions."""
    back = source.find("Back to predictions")
    resting = source.find("pl-props-resting")
    if back < 0 or resting < 0 or resting > back:
        return "Out-of-season props are not listed above Back to predictions."
    details_at = source.rfind("<details", 0, resting + 1)
    if details_at >= 0:
        return (
            "Out-of-season props are inside a collapsed group. "
            "They should be listed above Back to predictions."
        )
    return None


def footer_gap_issue(base_css: str) -> str | None:
    if "min-height:100vh" not in re.sub(r"\s+", "", base_css):
        return None
    footer = re.search(r"\.site-footer\{[^}]*\}", re.sub(r"\s+", "", base_css))
    if footer and "margin-top:auto" in footer.group(0):
        return None
    body = re.search(r"body\{[^}]*min-height:100vh[^}]*\}", re.sub(r"\s+", "", base_css))
    if body and "display:flex" in body.group(0):
        return None
    return (
        "Short pages, including Account, show white under the footer. "
        "The page background is at least a full screen tall and the footer is not pinned to the bottom."
    )


def blog_leak_issues(posts) -> list[str]:
    found = []
    for post in posts or []:
        if not isinstance(post, dict):
            continue
        blob = json.dumps(post, ensure_ascii=False)
        hit = BLOG_LEAK.search(blob)
        if not hit:
            continue
        title = str(post.get("title") or post.get("slug") or "untitled")[:80]
        found.append(f"{title}: {hit.group(0)}")
        if len(found) >= 8:
            break
    if not found:
        return []
    extra = "" if len(found) < 8 else " (first 8)"
    return [
        "Blog posts include a prediction or a projected score"
        + extra
        + ". "
        + " | ".join(found)
    ]


def results_board_issues(html: str) -> list[str]:
    if not html:
        return []
    issues = []
    plain_headings = " ".join(re.sub(r"<[^>]+>", " ", m.group(1)) for m in HEADING_RE.finditer(html))
    if re.search(r"betting", plain_headings, re.I) and "gambler" not in plain_headings.lower():
        issues.append("A results heading still says betting.")
    if re.search(r"Consensus Based Betting", html, re.I):
        issues.append('Chart title still says "Consensus Based Betting Records".')
    if not re.search(r"Consensus(?:\s+Based)?(?:\s+Betting)?\s+Records", html, re.I):
        issues.append("Results are missing the consensus records chart.")
    if not re.search(r"PL vs (?:Market|Books)", html, re.I):
        issues.append("Results are missing PL vs Market.")
    plain = re.sub(r"<[^>]+>", " ", html)
    if not re.search(r"XSharp\s*[·•—–-]?\s*Totals", plain, re.I):
        issues.append("Results are missing Prediction Lab · XSharp totals.")
    for label, pattern in RESULTS_WINDOWS:
        chunk = _window(html, pattern)
        if chunk is None:
            continue
        missing = [name for name, rex in SPREAD_TOTAL_LABELS if not rex.search(chunk)]
        if missing:
            issues.append(f"{label} is missing {', '.join(missing)}.")
        naked = _records_without_roi(chunk)
        if naked:
            issues.append(f"{label} has {naked} record(s) and no ROI next to them.")
    # Dedupe while keeping order.
    out = []
    for item in issues:
        if item not in out:
            out.append(item)
    return out


def _window(html: str, pattern: str) -> str | None:
    match = re.search(pattern, html, re.I)
    if not match:
        return None
    rest = html[match.start():]
    nxt = re.search(r"<h2\b", rest[10:], re.I)
    if not nxt:
        return rest[:20000]
    return rest[: 10 + nxt.start()]


def _records_without_roi(chunk: str) -> int:
    naked = 0
    for match in RECORD_RE.finditer(chunk):
        if int(match.group(1)) > 400:
            continue
        tail = chunk[match.end(): match.end() + 500]
        if "ROI" not in tail and "roi" not in tail.lower():
            naked += 1
    return naked


def _scores(conn, sport: str, team: str, before: str, limit: int):
    rows = conn.execute(
        """SELECT home_team_id, home_score, away_score
           FROM games
           WHERE sport = ? COLLATE NOCASE
             AND home_score IS NOT NULL AND away_score IS NOT NULL
             AND (home_team_id = ? COLLATE NOCASE OR away_team_id = ? COLLATE NOCASE)
             AND date(game_date) < date(?)
           ORDER BY date(game_date) DESC, game_id DESC
           LIMIT ?""",
        (sport, team, team, before, limit),
    ).fetchall()
    scored, totals = [], []
    for home, hs, away_s in rows:
        hs, away_s = float(hs), float(away_s)
        scored.append(hs if str(home).lower() == team.lower() else away_s)
        totals.append(hs + away_s)
    return scored, totals


def _meetings(conn, sport, home, away, before, limit=10):
    rows = conn.execute(
        """SELECT home_team_id, home_score, away_score
           FROM games
           WHERE sport = ? COLLATE NOCASE
             AND home_score IS NOT NULL AND away_score IS NOT NULL
             AND (
                (home_team_id = ? COLLATE NOCASE AND away_team_id = ? COLLATE NOCASE)
                OR (home_team_id = ? COLLATE NOCASE AND away_team_id = ? COLLATE NOCASE)
             )
             AND date(game_date) < date(?)
           ORDER BY date(game_date) DESC, game_id DESC
           LIMIT ?""",
        (sport, home, away, away, home, before, limit),
    ).fetchall()
    home_pts, away_pts, totals = [], [], []
    for row_home, hs, away_s in rows:
        hs, away_s = float(hs), float(away_s)
        if str(row_home).lower() == home.lower():
            home_pts.append(hs)
            away_pts.append(away_s)
        else:
            home_pts.append(away_s)
            away_pts.append(hs)
        totals.append(hs + away_s)
    return home_pts, away_pts, totals


def _xs_line(conn, game_id: str, card: str):
    match = re.search(r'data-xs-total="([^"]+)"', card or "")
    if match:
        try:
            return float(re.search(r"\d+(?:\.\d+)?", match.group(1)).group(0))
        except (AttributeError, ValueError, TypeError):
            pass
    try:
        row = conn.execute(
            "SELECT lock_xs_total FROM predictions WHERE game_id = ? AND lock_xs_total IS NOT NULL LIMIT 1",
            (game_id,),
        ).fetchone()
    except sqlite3.Error:
        return None
    if not row or row[0] is None:
        return None
    try:
        value = float(row[0])
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def h2h_issues_for_cards(conn, sport: str, cards: list[dict], sample: int = 8) -> list[str]:
    examples = []
    checked = 0
    for card in cards:
        html = (card or {}).get("html") or ""
        gid = GAME_ID.search(html)
        if not gid:
            continue
        shown = H2H_VALUE.search(html)
        if not shown:
            continue
        try:
            row = conn.execute(
                "SELECT sport, home_team_id, away_team_id, date(game_date) FROM games WHERE game_id = ?",
                (gid.group(1),),
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT sport, home_team_id, away_team_id, date(game_date) "
                    "FROM predictions WHERE game_id = ? LIMIT 1",
                    (gid.group(1),),
                ).fetchone()
        except sqlite3.Error:
            return [f"{sport} H2H formula could not be read from the database."]
        if not row or not row[1] or not row[2] or not row[3]:
            continue
        _sport, home, away, day = row
        line = _xs_line(conn, gid.group(1), html)
        home_form, home_totals = _scores(conn, _sport, home, day, 6)
        away_form, away_totals = _scores(conn, _sport, away, day, 6)
        form = project(home_form, away_form, home_totals + away_totals, line, home, away)
        h_pts, a_pts, m_totals = _meetings(conn, _sport, home, away, day, 10)
        meetings = project(h_pts, a_pts, m_totals, line, home, away)
        issue = h2h_formula_issue(shown.group(1), form, meetings, line)
        checked += 1
        if issue:
            examples.append(f"{away} at {home}: {issue}")
        if checked >= sample:
            break
    if not examples:
        return []
    preview = " | ".join(examples[:3])
    return [f"{sport} H2H on {len(examples)} sampled card(s) does not match the formula. {preview}"]


def _college_keys(sport: str) -> set[str]:
    path = ROOT / "data" / ("ncaaf_team_espn_ids.json" if sport == "NCAAF" else "ncaa_basketball_team_ids.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    if isinstance(data, dict):
        return set(data.keys())
    return set()


def _db_path() -> Path | None:
    for path in (Path("/data/sports_predictions_original.db"), ROOT / "sports_predictions_original.db"):
        if path.is_file():
            return path
    return None


def run_checks(session, base: str, timeout: float = 20) -> list[Issue]:
    issues: list[Issue] = []
    issues.extend(_static_issues())
    sports = _json(session, base, "/api/web/sports", timeout)
    sport_rows = (sports or {}).get("sports") if isinstance(sports, dict) else None
    if sport_rows is None:
        issues.append(Issue(
            "featured section", "WARN",
            "Sports list did not load, so Featured could not be checked.",
            url="/api/web/sports",
        ))
    else:
        jsx = (ROOT / "web" / "src" / "components" / "SportsList.jsx").read_text(encoding="utf-8", errors="ignore")
        bundle_path = ROOT / "static" / "web" / "assets" / "index-NEspdm1k.js"
        bundle = bundle_path.read_text(encoding="utf-8", errors="ignore") if bundle_path.is_file() else ""
        featured_rule = 'C.status==="In season"&&["NBA","NHL","MLB","NFL","SOCCER","NCAAB","NCAAF"]'
        if "alwaysFeatured" not in jsx or "In season" not in jsx or featured_rule not in bundle:
            for message in featured_issues(sport_rows):
                issues.append(Issue("featured section", "FAIL", message, url="/api/web/sports"))

    try:
        from audit_config import is_offseason
        nfl_in_season = not is_offseason("NFL")
    except Exception:
        nfl_in_season = True

    conn = None
    db_path = _db_path()
    if db_path is not None:
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        except sqlite3.Error:
            conn = None
    if conn is None:
        issues.append(Issue(
            "H2H formula", "WARN",
            "No database was opened, so the H2H formula was not compared to the cards.",
        ))

    for sport in PICK_FACE_SPORTS:
        slug = "soccer-picks" if sport == "SOCCER" else f"{sport.lower()}-picks"
        payload = _json(session, base, f"/api/web/sports/{slug}/cards?limit=40&cached=1", timeout)
        cards = (payload or {}).get("cards") if isinstance(payload, dict) else None
        if not cards:
            issues.append(Issue(
                f"{sport} cards", "WARN",
                f"No saved {sport} cards to check.",
                url=f"/api/web/sports/{slug}/cards",
            ))
            continue
        blobs = [(card or {}).get("html") or "" for card in cards]
        face = pick_face_issue(sport, blobs)
        if face:
            issues.append(Issue(f"{sport} card face", "FAIL", face, url=f"/{slug}"))
        if sport == "NFL":
            dates = [(card or {}).get("date") or "" for card in cards]
            week = nfl_week_issue(dates, nfl_in_season)
            if week:
                issues.append(Issue("NFL week", "FAIL", week, url="/nfl-picks"))
        if sport == "SOCCER":
            draw = soccer_draw_issue(blobs)
            if draw:
                issues.append(Issue("soccer draw", "FAIL", draw, url="/soccer-picks"))
        if sport in COLLEGE_SPORTS:
            keys = _college_keys(sport)
            bad = []
            for html in blobs:
                for name in TEAM_NAME.findall(html):
                    problem = college_name_issue(name, keys)
                    if problem and problem not in bad:
                        bad.append(problem)
                    if len(bad) >= 4:
                        break
            if bad:
                issues.append(Issue(
                    f"{sport} team names", "FAIL",
                    f"{sport} cards are missing the school and team name. " + " | ".join(bad[:4]),
                    url=f"/{slug}",
                ))
        if conn is not None:
            try:
                for message in h2h_issues_for_cards(conn, sport, cards):
                    issues.append(Issue(f"{sport} H2H formula", "FAIL", message, url=f"/{slug}"))
            except sqlite3.Error as exc:
                issues.append(Issue(f"{sport} H2H formula", "WARN", str(exc), url=f"/{slug}"))
    if conn is not None:
        conn.close()

    props = _json(session, base, "/api/web/props-navigation?date=", timeout)
    leagues = _json(session, base, "/api/web/soccer-leagues", timeout)
    issues.extend(_props_live_issues(props, leagues))

    for sport, slug in (
        ("NBA", "nba-results"), ("NHL", "nhl-results"), ("NFL", "nfl-results"),
        ("MLB", "mlb-results"), ("NCAAB", "ncaab-results"), ("NCAAW", "ncaaw-results"),
        ("NCAAF", "ncaaf-results"), ("WNBA", "wnba-results"), ("CFL", "cfl-results"),
        ("SOCCER", "soccer-results"),
    ):
        page = _text(session, base, f"/{slug}", timeout)
        chart = _text(session, base, f"/{slug}?view=chart", timeout)
        if page is None and chart is None:
            issues.append(Issue(
                f"{sport} results board", "WARN",
                f"{sport} results did not load, so the board was not checked.",
                url=f"/{slug}",
            ))
            continue
        combined = (page or "") + "\n" + (chart or "")
        for message in results_board_issues(combined):
            issues.append(Issue(f"{sport} results board", "FAIL", message, url=f"/{slug}"))

    blog = _text(session, base, "/blog", timeout) or ""
    posts = _blog_posts()
    leaks = blog_leak_issues(posts)
    if not leaks and blog and BLOG_LEAK.search(blog):
        leaks = ["The blog page HTML includes a prediction or a projected score."]
    for message in leaks:
        issues.append(Issue("blog predictions", "FAIL", message, url="/blog"))
    return issues


def _props_live_issues(props, leagues) -> list[Issue]:
    issues = []
    rows = (props or {}).get("sports") if isinstance(props, dict) else None
    if rows is None:
        issues.append(Issue(
            "props", "WARN",
            "Props navigation did not load.",
            url="/api/web/props-navigation",
        ))
        return issues
    by_league = {str(row.get("league") or "").upper(): row for row in rows}
    today = 0
    if isinstance(leagues, dict):
        today = sum(int(n or 0) for n in (leagues.get("today") or {}).values())
    soccer = by_league.get("SOCCER") or {}
    note = str(soccer.get("note") or soccer.get("reason") or "")
    count = soccer.get("count")
    if today > 0 and re.search(r"no games", note, re.I):
        issues.append(Issue(
            "props soccer", "FAIL",
            f"Props says soccer has no games, and soccer has {today} game(s) today.",
            url="/player-props",
        ))
    ufc = by_league.get("UFC") or {}
    ufc_note = str(ufc.get("note") or "")
    if ufc.get("status") in ("not_loaded", "building") or ufc_note.strip().lower() in {"loading…", "loading..."}:
        issues.append(Issue(
            "props UFC", "FAIL",
            "UFC props stay on Loading.",
            url="/player-props",
        ))
    return issues


def _static_issues() -> list[Issue]:
    issues = []
    css_path = ROOT / "web" / "src" / "styles.css"
    try:
        css = css_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        css = ""
    dogs = dogs_underdog_color_issue(css)
    if dogs:
        issues.append(Issue("dogs underdog color", "FAIL", dogs, url="/dogs"))
    nav_path = ROOT / "web" / "src" / "components" / "PropsNav.jsx"
    try:
        nav = nav_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        nav = ""
    resting = props_out_of_season_issue(nav)
    if resting:
        issues.append(Issue("props out of season", "FAIL", resting, url="/player-props"))
    base_path = ROOT / "templates" / "base.html"
    try:
        base_css = base_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        base_css = ""
    gap = footer_gap_issue(base_css)
    if gap:
        issues.append(Issue("footer gap", "FAIL", gap, url="/account"))
    return issues


def _blog_posts():
    path = ROOT / "data" / "blog_posts.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("posts", "items", "blog_posts"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def _json(session, base: str, path: str, timeout: float):
    try:
        response = session.get(base.rstrip("/") + path, timeout=timeout)
    except Exception:
        return None
    if getattr(response, "status_code", 0) != 200:
        return None
    try:
        return response.json()
    except Exception:
        return None


def _text(session, base: str, path: str, timeout: float):
    try:
        response = session.get(base.rstrip("/") + path, timeout=timeout)
    except Exception:
        return None
    if getattr(response, "status_code", 0) != 200:
        return None
    return getattr(response, "text", None)
