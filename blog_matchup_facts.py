"""Read-only matchup facts for blog articles. Does not write picks or results."""
from __future__ import annotations

from functools import lru_cache
import sqlite3
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_SHOW = ("Out", "Doubtful", "Injured Reserve", "IR", "Suspended")


def _db_path() -> Path | None:
    for path in (Path("/data/sports_predictions_original.db"), _ROOT / "sports_predictions_original.db"):
        if path.is_file():
            return path
    return None


def _connect():
    path = _db_path()
    if path is None:
        return None
    try:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return None


def _rows(conn, sql, params):
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _team_clause(column: str) -> str:
    return (
        f"({column} = ? COLLATE NOCASE OR {column} LIKE ? COLLATE NOCASE)"
    )


@lru_cache(maxsize=1024)
def recent_games(sport: str, team: str, limit: int = 3, before_date: str = "") -> list[dict]:
    """Each team's own last finals: date, opponent, points scored, points allowed."""
    name = (team or "").strip()
    if not name:
        return []
    conn = _connect()
    if conn is None:
        return []
    from college_history_names import names_for
    names = names_for(sport, name)
    clauses = " OR ".join(_team_clause(column) for column in ("home_team_id", "away_team_id") for _ in names)
    parameters = tuple(value for _ in ("home", "away") for alias in names for value in (alias, alias + "%"))
    try:
        rows = _rows(
            conn,
            f"""SELECT date(game_date), home_team_id, away_team_id, home_score, away_score
                FROM games
                WHERE sport = ? COLLATE NOCASE
                  AND home_score IS NOT NULL AND away_score IS NOT NULL
                  AND (? = '' OR date(game_date) < date(?))
                  AND ({clauses})
                ORDER BY date(game_date) DESC, game_id DESC
                LIMIT ?""",
            (sport, before_date, before_date, *parameters, limit),
        )
    finally:
        conn.close()
    out = []
    for day, home, away, hs, aws in rows:
        try:
            hs, aws = int(hs), int(aws)
        except (TypeError, ValueError):
            continue
        if any(str(home).lower().startswith(alias.lower()) for alias in names):
            opponent, scored, allowed = away, hs, aws
        else:
            opponent, scored, allowed = home, aws, hs
        out.append({
            "date": str(day or ""),
            "opponent": str(opponent or "opponent"),
            "scored": scored,
            "allowed": allowed,
        })
    return out


def concise_basketball_preview(sport, away, home, day, game_info=None):
    """Short editorial text from results strictly before the matchup date."""
    from datetime import datetime
    info = game_info or {}
    try:
        match_day = datetime.strptime(day, "%Y-%m-%d")
        display = match_day.strftime("%B %-d, %Y")
        year = match_day.year if sport == "WNBA" or match_day.month >= 7 else match_day.year - 1
        season_start = f"{year}-01-01" if sport == "WNBA" else f"{year}-07-01"
    except ValueError:
        display = day
        season_start = ""
    def history_for(team, limit=3):
        return [game for game in recent_games(sport, team, limit=limit, before_date=day)
                if game["date"] >= season_start]
    histories = {team: history_for(team) for team in (away, home)}
    venue = f" at {info['venue']}" if info.get("venue") else ""
    when = f" Tipoff is listed for {info['time']}." if info.get("time") else ""
    lead = f"{away} visit {home} on {display}{venue}.{when}"
    available = all(histories.values())
    if not available and any(histories.values()):
        for team in (away, home):
            if histories[team]:
                histories[team] = history_for(team, limit=5)
    elif available and sum(len(games) for games in histories.values()) < 6:
        richer = max((away, home), key=lambda team: len(histories[team]))
        other = home if richer == away else away
        histories[richer] = history_for(richer, limit=6 - len(histories[other]))
    if available:
        away_latest, home_latest = histories[away][0], histories[home][0]
        away_won = away_latest["scored"] > away_latest["allowed"]
        home_won = home_latest["scored"] > home_latest["allowed"]
        if away_won != home_won:
            winner, loser = (away, home) if away_won else (home, away)
            lead += f" {winner} come into the matchup after a win, while {loser} are looking to respond to a defeat."
        else:
            lead += (" Both teams won their most recent recorded game, putting their recent scoring form in focus."
                     if away_won else " Both teams lost their most recent recorded game, making the response at each end the central storyline.")
    recent = []
    for team in (away, home):
        games = histories[team]
        if not games:
            recent.append(f"{team} recent form: N/A — current-season final scores are unavailable.")
            continue
        details = []
        for game in games:
            try:
                dated = datetime.strptime(game["date"], "%Y-%m-%d").strftime("%b. %-d, %Y")
            except ValueError:
                dated = game["date"]
            scored, allowed, opponent = game["scored"], game["allowed"], game["opponent"]
            if scored > allowed:
                details.append(f"beat {opponent} {scored}–{allowed} on {dated}")
            elif scored < allowed:
                details.append(f"lost {allowed}–{scored} to {opponent} on {dated}")
            else:
                details.append(f"finished level at {scored}–{allowed} with {opponent} on {dated}")
        wins = sum(g["scored"] > g["allowed"] for g in games)
        losses = sum(g["scored"] < g["allowed"] for g in games)
        scoring = sum(g["scored"] for g in games) / len(games)
        allowed = sum(g["allowed"] for g in games) / len(games)
        recent.append(
            f"{team} {('; '.join(details))}. That is a {wins}–{losses} record across these "
            f"{len(games)} games, averaging {scoring:.1f} points scored and {allowed:.1f} allowed."
        )
    analysis = []
    if not available and any(histories.values()):
        team = next(team for team in (away, home) if histories[team])
        games = histories[team]
        scored = [game["scored"] for game in games]
        conceded = [game["allowed"] for game in games]
        margin = sum(scored) - sum(conceded)
        close = sum(abs(game["scored"] - game["allowed"]) <= 10 for game in games)
        analysis.append(
            f"Across these {len(games)} recorded games, {team} scored {sum(scored)} points "
            f"and conceded {sum(conceded)}, a combined scoring margin of {margin:+d}. "
            f"Their scoring ranged from {min(scored)} to {max(scored)} points, while opponents "
            f"finished between {min(conceded)} and {max(conceded)}. "
            f"{close} of the {len(games)} results were decided by ten points or fewer. "
            "This is a limited recent-results sample, not a full-season record or a "
            "like-for-like comparison with the other team."
        )
        wins = [game["scored"] for game in games if game["scored"] > game["allowed"]]
        losses = [game["scored"] for game in games if game["scored"] < game["allowed"]]
        if wins and losses:
            analysis[-1] += (
                f" In victories, {team} averaged {sum(wins) / len(wins):.1f} points; "
                f"in defeats, they averaged {sum(losses) / len(losses):.1f}, across the available results."
            )
    if available:
        a = sum(g["scored"] for g in histories[away]) / len(histories[away])
        h = sum(g["allowed"] for g in histories[home]) / len(histories[home])
        analysis.append(
            f"The key comparison is {away}'s recent {a:.1f}-point scoring average against "
            f"the {h:.1f} points {home} have allowed per game in this sample. "
            f"Those results came against different opponents, so they offer context rather than "
            f"a direct forecast. For {home}, containing that scoring is the immediate challenge; "
            f"for {away}, the task is to carry their recent production into this matchup."
        )
    return {"intro": [lead], "recent": recent, "analysis": analysis, "injuries": []}


@lru_cache(maxsize=1024)
def reported_absences(sport: str, team: str, limit: int = 6) -> list[str]:
    """Stored Out / Doubtful / IR names only. Empty when nothing is stored."""
    name = (team or "").strip()
    if not name:
        return []
    conn = _connect()
    if conn is None:
        return []
    marks = ",".join("?" for _ in _SHOW)
    try:
        rows = _rows(
            conn,
            f"""SELECT player_name, status, injury_type
                FROM injuries
                WHERE sport = ? COLLATE NOCASE
                  AND ({_team_clause('team_name')})
                  AND status IN ({marks})
                LIMIT ?""",
            (sport, name, name + "%", *_SHOW, limit),
        )
    finally:
        conn.close()
    lines = []
    for player, status, reason in rows:
        bit = f"{player} ({status}"
        if reason:
            bit += f", {reason}"
        bit += ")"
        lines.append(bit)
    return lines


def recent_paragraph(team: str, games: list[dict]) -> str:
    if not games:
        return f"No recent final is stored for {team}."
    bits = []
    for game in games:
        bits.append(
            f"{game['date']}: {game['scored']}–{game['allowed']} against {game['opponent']}"
        )
    label = "game" if len(games) == 1 else "games"
    return f"{team} in the last {len(games)} stored {label}: " + "; ".join(bits) + "."


def injury_paragraph(away: str, home: str, away_out: list[str], home_out: list[str]) -> str:
    if not away_out and not home_out:
        return f"No reported absences are stored for {away} or {home}."
    parts = []
    if away_out:
        parts.append(f"{away}: " + "; ".join(away_out))
    else:
        parts.append(f"{away}: none stored")
    if home_out:
        parts.append(f"{home}: " + "; ".join(home_out))
    else:
        parts.append(f"{home}: none stored")
    return "Reported absences — " + ". ".join(parts) + "."


def matchup_paragraphs(sport: str, away: str, home: str) -> list[str]:
    away_games = recent_games(sport, away)
    home_games = recent_games(sport, home)
    away_out = reported_absences(sport, away)
    home_out = reported_absences(sport, home)
    return [
        recent_paragraph(away, away_games),
        recent_paragraph(home, home_games),
        injury_paragraph(away, home, away_out, home_out),
    ]
