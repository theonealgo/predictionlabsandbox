"""The owner-miss checker flags the formula and the shared misses, and stays quiet when they are fixed."""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "qa"))

import owner_miss_checks as checks  # noqa: E402


ORL = [101, 118, 104, 108, 116, 86]
ORL_TOTALS = [207, 223, 200, 209, 207, 190]
PHI = [93, 98, 119, 103, 93, 111]
PHI_TOTALS = [203, 205, 222, 200, 224, 198]
H2H_PHI = [121, 109, 103, 103, 136, 99, 102, 102, 86, 125]
H2H_ORL = [116, 97, 91, 144, 124, 104, 94, 106, 98, 113]
H2H_TOTALS = [a + b for a, b in zip(H2H_PHI, H2H_ORL)]
LINE = 216.5


def test_last6_and_last10_match_the_independent_benchmarks():
    form = checks.project(ORL, PHI, ORL_TOTALS + PHI_TOTALS, LINE, "Orlando Magic", "Philadelphia 76ers")
    meetings = checks.project(H2H_PHI, H2H_ORL, H2H_TOTALS, LINE, "Philadelphia 76ers", "Orlando Magic")
    assert form["avg_a"] == 105.50
    assert form["avg_b"] == 102.83
    assert form["total"] == 208.33
    assert form["spread"] == "Orlando Magic -2.67"
    assert (form["over"], form["under"]) == (3, 9)
    assert meetings["avg_a"] == 108.60
    assert meetings["avg_b"] == 108.70
    assert meetings["total"] == 217.30
    assert meetings["spread"] == "Orlando Magic -0.10"
    assert (meetings["over"], meetings["under"]) == (4, 6)
    assert round(abs(form["total"] - meetings["total"]) + 1e-9, 2) == 8.97


def test_h2h_card_must_match_meetings_not_the_market_line():
    form = checks.project(ORL, PHI, ORL_TOTALS + PHI_TOTALS, LINE, "Orlando Magic", "Philadelphia 76ers")
    meetings = checks.project(H2H_PHI, H2H_ORL, H2H_TOTALS, LINE, "Philadelphia 76ers", "Orlando Magic")
    good = "217.30 · Orlando Magic -0.10 · Combined record: 4-6 Over"
    assert checks.h2h_formula_issue(good, form, meetings, LINE) is None
    mixed = "216.5 · Orlando Magic -2.5 · Combined record: 3-9 Over"
    issue = checks.h2h_formula_issue(mixed, form, meetings, LINE)
    assert issue
    assert "XSharp line" in issue
    form_only = "208.33 · Orlando Magic -2.67 · Combined record: 3-9 Over"
    issue = checks.h2h_formula_issue(form_only, form, meetings, LINE)
    assert "last-6 form" in issue


def test_h2h_query_uses_points_scored_and_meetings():
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE games (game_id TEXT, sport TEXT, game_date TEXT, "
        "home_team_id TEXT, away_team_id TEXT, home_score REAL, away_score REAL)"
    )
    conn.execute(
        "CREATE TABLE predictions (game_id TEXT, lock_xs_total REAL, sport TEXT, "
        "home_team_id TEXT, away_team_id TEXT, game_date TEXT)"
    )
    # Upcoming game the card is about.
    conn.execute(
        "INSERT INTO predictions VALUES ('NBA_1', 216.5, 'NBA', 'Philadelphia 76ers', 'Orlando Magic', '2026-12-12')"
    )
    # Orlando recent form, newest first in the query (dates descending).
    orl_games = list(zip(
        ["2026-12-10", "2026-12-08", "2026-12-06", "2026-12-04", "2026-12-02", "2026-11-30"],
        ORL, ORL_TOTALS,
    ))
    for i, (day, scored, total) in enumerate(orl_games):
        opp = total - scored
        conn.execute(
            "INSERT INTO games VALUES (?,?,?,?,?,?,?)",
            (f"o{i}", "NBA", day, "Orlando Magic", f"Opp {i}", scored, opp),
        )
    phi_games = list(zip(
        ["2026-12-11", "2026-12-09", "2026-12-07", "2026-12-05", "2026-12-03", "2026-12-01"],
        PHI, PHI_TOTALS,
    ))
    for i, (day, scored, total) in enumerate(phi_games):
        opp = total - scored
        conn.execute(
            "INSERT INTO games VALUES (?,?,?,?,?,?,?)",
            (f"p{i}", "NBA", day, f"Other {i}", "Philadelphia 76ers", opp, scored),
        )
    for i, (phi, orl, total) in enumerate(zip(H2H_PHI, H2H_ORL, H2H_TOTALS)):
        conn.execute(
            "INSERT INTO games VALUES (?,?,?,?,?,?,?)",
            (f"h{i}", "NBA", f"2024-01-{i+1:02d}", "Philadelphia 76ers", "Orlando Magic", phi, orl),
        )
    card = (
        '<div data-game-id="NBA_1" data-xs-total="216.5">'
        '<span class="sf-label">H2H Last 10</span><span class="sf-val">'
        "216.5 · Orlando -2.5 · Combined record: 3-9 Over"
        "</span></div>"
    )
    issues = checks.h2h_issues_for_cards(conn, "NBA", [{"html": card}])
    assert issues
    assert "208.33" in issues[0]
    assert "217.30" in issues[0]
    good = card.replace(
        "216.5 · Orlando -2.5 · Combined record: 3-9 Over",
        "217.30 · Orlando Magic -0.10 · Combined record: 4-6 Over",
    )
    assert checks.h2h_issues_for_cards(conn, "NBA", [{"html": good}]) == []


def test_shared_misses_flag_and_clear():
    sports = [
        {"key": "NBA", "status": "In season", "statusText": "In season"},
        {"key": "NHL", "status": "Today", "statusText": "Today · 4"},
    ]
    assert checks.featured_issues(sports) == [] or "NBA" in checks.featured_issues(sports)[0]
    assert "NBA" in checks.featured_issues(sports)[0]
    sports[0]["status"] = "Today"
    sports[0]["statusText"] = "Today · 2"
    assert checks.featured_issues(sports) == []

    assert checks.nfl_week_issue(["2026-12-10"], True)
    assert checks.nfl_week_issue(["2026-12-10", "2026-12-13", "2026-12-14"], True) is None
    assert checks.nfl_week_issue(["2026-12-10"], False) is None

    old = '<div class="team-name">Duke</div>'
    assert checks.pick_face_issue("NCAAB", [old])
    assert checks.pick_face_issue("TENNIS", [old]) is None
    assert checks.pick_face_issue("NCAAB", ['<div class="pl-pick-v2"><div class="team-name">Duke</div></div>']) is None

    keys = ["duke", "duke blue devils", "wildcats", "kentucky", "kentucky wildcats"]
    assert checks.college_name_issue("Duke Blue Devils", keys) is None
    assert "short name" in checks.college_name_issue("Duke", keys)
    assert checks.college_name_issue("Wildcats", keys)

    assert checks.soccer_draw_issue(['<div class="pl-pick-v2 team-name">Arsenal</div>'])
    assert checks.soccer_draw_issue([
        '<div class="pl-pick-v2" data-soccer-draw-pick="1"><span class="pl-v2-draw-dot is-pick">Draw</span></div>'
    ]) is None

    blue = ".is-dog-spread{color:#b91c1c}.is-dogs-body .ml-num.dog{color:#1d4ed8}"
    assert checks.dogs_underdog_color_issue(blue)
    red = ".is-dogs-body .ml-num.dog{color:#1d4ed8}.is-dog-spread{color:#b91c1c}"
    # Red rule is later, so the blue rule is not after the red rule.
    assert checks.dogs_underdog_color_issue(red) is None

    nav = '<details class="pl-props-resting"><summary>Out of season</summary></details><a>Back to predictions</a>'
    assert checks.props_out_of_season_issue(nav)
    listed = '<div class="pl-props-resting">MLB</div><a>Back to predictions</a>'
    assert checks.props_out_of_season_issue(listed) is None

    gap = "body{min-height:100vh;background:#fff}.site-footer{padding:22px}"
    assert checks.footer_gap_issue(gap)
    pinned = "body{min-height:100vh;display:flex}.site-footer{margin-top:auto}"
    assert checks.footer_gap_issue(pinned) is None

    leaks = checks.blog_leak_issues([{
        "title": "Army and Navy",
        "excerpt": "Sharp Consensus currently gives Navy a 77.4% win probability.",
    }])
    assert leaks
    assert checks.blog_leak_issues([{"title": "Army and Navy", "excerpt": "Army won two of its last three games."}]) == []

    board = """
    <h2>Last Night's NBA Results</h2>
    <div class="daily-model">Prediction Lab Spread</div>
    <div class="daily-rec">10-8</div>
    <div class="daily-model">XSharp Over/Under</div>
    <div class="daily-rec">9-9</div>
    <h2>Consensus Based Betting Records</h2>
    """
    issues = checks.results_board_issues(board)
    assert any("XSharp spread" in item for item in issues)
    assert any("Prediction Lab total" in item for item in issues)
    assert any("ROI" in item for item in issues)
    assert any("Betting" in item for item in issues)
    fixed = """
    <h2>Last Night's NBA Results</h2>
    <div>Prediction Lab Spread</div><div class="daily-rec">10-8</div><div>ROI +2.0%</div>
    <div>XSharp Spread</div><div class="daily-rec">8-10</div><div>ROI -1.0%</div>
    <div>Prediction Lab Total</div><div class="daily-rec">9-9</div><div>ROI +0.5%</div>
    <div>XSharp Over/Under</div><div class="daily-rec">11-7</div><div>ROI +3.0%</div>
    <h2>Consensus records</h2>
    <div>PL vs Market</div>
    <div>Prediction Lab · XSharp — Totals</div>
    """
    assert checks.results_board_issues(fixed) == []
