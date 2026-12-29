"""
NCAAW — Women's college basketball predictions & results.

Route shortcuts and full results-page rendering for NCAA Division I
women's basketball, extracted from the generic _render_daily_sport_results_page
pipeline in NHL77FINAL.py.

Login, navigation, database, book odds, and multi-sport routing stay in
NHL77FINAL.py.  Import helpers lazily via main() to avoid circular imports
at module load.
"""
from __future__ import annotations

import time as _time
import json
import math
from collections import defaultdict
from datetime import datetime, timedelta

from sports._sport_base import main, register_shortcut

SPORT = 'NCAAW'
PICKS_SLUG = 'ncaaw-picks'
RESULTS_SLUG = 'ncaaw-results'
EFFICIENCY_RESULTS_MARKER = '<!-- ncaaw-saved-efficiency-v2 -->'


def _number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def saved_efficiency_fields(row):
    """Recover a saved forecast, never a postgame model/ensemble substitute."""
    raw = row['efficiency_lock_card_json']
    try:
        snapshot = json.loads(raw or '{}')
    except (TypeError, ValueError):
        snapshot = {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    probability = _number(snapshot.get('efficiency_prob'))
    if probability is not None:
        probability = probability * 100 if 0 <= probability <= 1 else probability
        if not 0 <= probability <= 100:
            probability = None
    spread = None
    for value in (
        snapshot.get('efficiency_spread'), snapshot.get('disp_pl_spread'),
        snapshot.get('our_spread'), row['efficiency_lock_pl_spread'],
    ):
        spread = _number(value)
        if spread is not None:
            break
    if probability is None and spread is not None:
        from sports.team_efficiency_attach import spread_to_home_prob_pct
        probability = spread_to_home_prob_pct(spread, SPORT)
    correct = None
    home, away = _number(row['home_score']), _number(row['away_score'])
    if probability is not None and home is not None and away is not None and home != away:
        correct = (probability >= 50) == (home > away)
    return {
        'efficiency_prob': probability,
        'efficiency_pick': ('home' if probability >= 50 else 'away') if probability is not None else None,
        'efficiency_correct': correct,
        'efficiency_missing_reason': (
            None if probability is not None else
            'No pregame Efficiency forecast was saved for this game.'
        ),
    }


def _restore_saved_efficiency(daily_results):
    for bucket in daily_results.values():
        for game in bucket.get('games') or []:
            saved = game.get('_ncaaw_saved_efficiency')
            if saved is not None:
                game.update(saved)


def attach_saved_efficiency(database, daily_results):
    """Restore recorded pregame Efficiency for already loaded results, read-only."""
    import sqlite3
    from pathlib import Path

    games = [game for bucket in daily_results.values() for game in bucket.get('games') or []]
    ids = list({str(game['game_id']) for game in games if game.get('game_id')})
    saved = {}
    read_failed = False
    if ids:
        try:
            conn = sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True, timeout=8)
            try:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    'SELECT game_id, lock_card_json, lock_pl_spread FROM predictions '
                    'WHERE sport=? AND game_id IN (' + ','.join('?' for _ in ids) + ')',
                    [SPORT, *ids],
                ).fetchall()
                saved = {str(row['game_id']): row for row in rows}
            finally:
                conn.close()
        except sqlite3.Error:
            read_failed = True
    for game in games:
        row = saved.get(str(game.get('game_id')))
        fields = saved_efficiency_fields({
            'efficiency_lock_card_json': row['lock_card_json'] if row is not None else None,
            'efficiency_lock_pl_spread': row['lock_pl_spread'] if row is not None else None,
            'home_score': game.get('home_score'), 'away_score': game.get('away_score'),
        })
        if read_failed:
            fields['efficiency_missing_reason'] = 'Saved pregame Efficiency data could not be read.'
        game.update(fields)


def attach_upcoming_pl_projection(card, sport, predictor_factory, *, now=None):
    """Fill missing PL fields with its existing score predictor, never XSharp."""
    from datetime import timezone

    if sport != SPORT or card.get('home_score') is not None or card.get('away_score') is not None:
        return False
    try:
        tipoff = datetime.fromisoformat(str(card.get('event_date')).replace('Z', '+00:00'))
        if tipoff.tzinfo is None or tipoff <= (now or datetime.now(timezone.utc)):
            return False
        snapshot = card.get('stored_lock_card')
        if not isinstance(snapshot, dict):
            snapshot = json.loads(card.get('lock_card_json') or '{}')
        if not isinstance(snapshot, dict):
            snapshot = {}
    except (TypeError, ValueError):
        return False
    need = {}
    for kind in ('spread', 'total'):
        values = (card.get('stored_lock_pl_' + kind), snapshot.get('disp_pl_' + kind),
                  snapshot.get('our_' + kind), card.get('naive_' + kind))
        need[kind] = all(_number(value) is None for value in values)
    if card.get('our_method') == 'college-ratings' or not any(need.values()):
        return False
    try:
        predictor = predictor_factory(SPORT)
        if predictor is None:
            return False
        values = predictor.predict_score(card.get('home_team_id', ''), card.get('away_team_id', ''), SPORT)
        home, away, spread, total = (_number(value) for value in values)
        if None in (home, away, spread, total) or min(home, away) < 0 or total <= 0:
            return False
    except Exception:
        return False
    if tipoff <= (now or datetime.now(timezone.utc)):
        return False
    # Internal model spreads are home-minus-away margins; the shared formatter
    # renders a positive value as "Home -N", not as a sportsbook home handicap.
    if need['spread']:
        card['naive_spread'] = card['our_spread'] = round(spread * 2) / 2
    if need['total']:
        card['naive_total'] = card['our_total'] = round(total * 2) / 2
    if all(need.values()):
        card['naive_home_score'] = card['our_home_pts'] = home
        card['naive_away_score'] = card['our_away_pts'] = away
    return True


def register_routes(app) -> None:
    """Register NCAAW-only Flask shortcuts."""
    register_shortcut(app, '/ncaaw', PICKS_SLUG)


def update_ncaaw_scores() -> None:
    """Fetch and update NCAAW scores via ESPN."""
    main().update_espn_scores(SPORT)


def render_sport_results_page(sport: str, *, season_start_dt=None):
    """Render /ncaaw-results — full generic results pipeline."""
    if sport != SPORT:
        return None

    m = main()

    # ── launch gate ──────────────────────────────────────────────
    min_live = m._SPORT_MIN_LIVE_DATES.get(sport)
    if min_live and datetime.now() < min_live:
        launch_txt = min_live.strftime('%B %-d, %Y')
        return m._results_fallback_page(
            sport,
            f"{m.SPORTS[sport]['name']} regular season results will appear "
            f"once games begin on {launch_txt}.",
        )

    # ── cache check ──────────────────────────────────────────────
    cache_key = f'{sport}_daily_results_html_v3'
    cache_ttl = m._SPORT_RESULTS_TTL_BY_SPORT.get(sport, 240)

    if not m._results_date_query_active():
        cached_page = m._SPORT_RESULTS_CACHE.get(cache_key)
        if isinstance(cached_page, dict):
            cached_ts = cached_page.get('ts')
            cached_html = cached_page.get('html')
            if (
                cached_ts is not None
                and cached_html
                and EFFICIENCY_RESULTS_MARKER in cached_html
                and (_time.time() - cached_ts) < cache_ttl
                and m._results_page_html_usable(cached_html)
            ):
                return cached_html
            stale_html, _ = m._stale_page_cache_get(
                m._SPORT_RESULTS_CACHE, cache_key, cache_ttl,
            )
            if (
                stale_html
                and EFFICIENCY_RESULTS_MARKER in stale_html
                and m._results_page_html_usable(stale_html)
            ):
                return stale_html

    # ── season snapshot ──────────────────────────────────────────
    snapshot_raw = m._load_sport_season_snapshot(sport)
    snapshot_stats = m._stats_from_season_snapshot(snapshot_raw)

    # ── background score sync ────────────────────────────────────
    m._start_background_score_sync(sport)

    # Request-path card window: Last Night + Last 7 only.
    # Early-season NCAAW used to load ~30 days / ~800 finals into
    # _compute_spread_total_for_daily on every /ncaaw-results hit (OOM risk).
    # Season boards come from the season snapshot when present; older nights
    # load when the visitor picks another date (saved page / date query).
    _CARD_LOOKBACK_DAYS = 7
    _CARD_NIGHT_LIMIT = 14

    # ── DB query for completed games ─────────────────────────────
    conn = m.get_db_connection()
    prob_sql = m._predictions_prob_select_sql(conn)
    season_start_dt, season_end_dt = m._results_season_bounds(sport, datetime.now())
    yesterday_dt = (datetime.now() - timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0,
    )
    card_start_dt = yesterday_dt - timedelta(days=_CARD_LOOKBACK_DAYS - 1)
    card_end_dt = yesterday_dt
    # Older night via ?date= — pull that calendar day only (plus the recent
    # window), not the whole season.
    _req_date = None
    try:
        from flask import has_request_context, request as _req
        if has_request_context():
            _raw = (_req.args.get('date') or '').strip()[:10]
            if len(_raw) == 10 and _raw[4] == '-' and _raw[7] == '-':
                _req_date = datetime.strptime(_raw, '%Y-%m-%d')
    except Exception:
        _req_date = None
    if _req_date is not None:
        if _req_date < card_start_dt:
            card_start_dt = _req_date
        if _req_date > card_end_dt:
            card_end_dt = _req_date
    if season_start_dt and card_start_dt < season_start_dt:
        card_start_dt = season_start_dt

    # Cap the SQL pull — do not haul 3000 season rows into memory to grade.
    completed_games = conn.execute(f'''
        SELECT g.*,
               {prob_sql},
               p.lock_card_json AS efficiency_lock_card_json,
               p.lock_pl_spread AS efficiency_lock_pl_spread
        FROM games g
        LEFT JOIN predictions p ON g.game_id = p.game_id AND +p.sport = ?
        WHERE g.sport = ? AND g.home_score IS NOT NULL
          AND date(g.game_date) >= date(?)
          AND date(g.game_date) <= date(?)
        ORDER BY g.game_date DESC
        LIMIT 500
    ''', (
        sport, sport,
        card_start_dt.strftime('%Y-%m-%d'),
        card_end_dt.strftime('%Y-%m-%d'),
    )).fetchall()

    completed_games = m._sort_game_rows_by_date_desc(completed_games)
    conn.close()

    if not completed_games:
        return m._results_fallback_page(
            sport,
            f"No {m.SPORTS[sport]['name']} results data available yet.",
        )

    # ── process completed games into daily results ───────────────
    daily_results = defaultdict(lambda: {'games': []})
    today_date = datetime.now().strftime('%Y-%m-%d')

    for game in completed_games:
        try:
            home_score = m._to_float_safe(game['home_score'])
            away_score = m._to_float_safe(game['away_score'])
            if home_score is None or away_score is None:
                continue
            home_won = home_score > away_score

            home_team = game['home_team_id']
            away_team = game['away_team_id']
            game_date = m._normalize_game_date_key(game['game_date'])

            glicko2_prob, trueskill_prob, elo_prob, xgb_prob, ens_prob = (
                m._model_probs_for_grading(
                    sport, game, home_team, away_team, game_date,
                )
            )

            game_info = {
                'game_id':        game['game_id'],
                'date':           game_date or 'Unknown',
                'home':           home_team,
                'away':           away_team,
                'league':         sport,
                'home_score':     int(home_score) if abs(home_score - round(home_score)) < 1e-6 else round(home_score, 1),
                'away_score':     int(away_score) if abs(away_score - round(away_score)) < 1e-6 else round(away_score, 1),
                'home_win':       home_won,
                'is_draw':        False,
                'glicko2_prob':   round(glicko2_prob   * 100, 1) if glicko2_prob   is not None else None,
                'trueskill_prob': round(trueskill_prob * 100, 1) if trueskill_prob is not None else None,
                'elo_prob':       round(elo_prob  * 100, 1) if elo_prob  is not None else None,
                'xgb_prob':       round(xgb_prob  * 100, 1) if xgb_prob  is not None else None,
                'ens_prob':       round(ens_prob  * 100, 1) if ens_prob  is not None else None,
                'model_data_note': None,
            }
            saved_efficiency = saved_efficiency_fields(game)
            game_info.update(saved_efficiency)
            game_info['_ncaaw_saved_efficiency'] = saved_efficiency

            # Generic binary ML grading (no draw_dec for basketball)
            m._soccer_sport._apply_soccer_ml_grading(
                game_info,
                draw_dec=None,
                glicko2_prob=glicko2_prob,
                trueskill_prob=trueskill_prob,
                elo_prob=elo_prob,
                xgb_prob=xgb_prob,
                ens_prob=ens_prob,
                home_won=home_won,
                is_draw=False,
            )

            daily_results[game_info['date']]['games'].append(game_info)
        except Exception as _row_err:
            _gid = None
            try:
                _gid = game['game_id']
            except Exception:
                pass
            m.logger.warning(
                f"Skipping {sport} results row (game_id={_gid}): {_row_err}"
            )
            continue

    # ── sorted dates & stats ─────────────────────────────────────
    yesterday = yesterday_dt.strftime('%Y-%m-%d')
    sorted_dates = m._recent_result_dates(
        daily_results,
        yesterday=yesterday,
        limit=_CARD_NIGHT_LIMIT,
        recent_window_days=_CARD_LOOKBACK_DAYS,
    )

    if snapshot_stats:
        _ov = snapshot_stats['total_over']
        _un = snapshot_stats['total_under']
        _gou = snapshot_stats['total_games_ou']
        _avg = snapshot_stats['avg_total']
        _bench = snapshot_stats['ou_bench']
        overall_stats = snapshot_stats['overall_stats']
        _st_stats = snapshot_stats['spread_total_stats']
        season_perf = snapshot_stats['season_perf']
        roi_total = snapshot_stats.get('roi_total') or {}
        m._attach_book_odds_to_daily_results(sport, daily_results, api_limit=0)
        m._compute_spread_total_for_daily(sport, daily_results, skip_efficiency=True)
        m._grade_efficiency_for_results(sport, daily_results)
        overall_stats = m._merge_snapshot_efficiency_into_overall(overall_stats, sport)
        m._finalize_daily_result_cards(sport, daily_results)
    else:
        _ov, _un, _gou, _avg, _bench = m._ou_stats(daily_results, sport)
        m._attach_book_odds_to_daily_results(sport, daily_results, api_limit=40)
        m._cache_market_lines_for_results(sport, daily_results, limit=150)
        m._attach_engine_odds_to_daily_results(sport, daily_results, limit=40)
        _st_stats = m._compute_spread_total_for_daily(sport, daily_results)
        _restore_saved_efficiency(daily_results)
        overall_stats = m.compute_overall_stats_from_daily(daily_results)
        overall_stats = m._merge_snapshot_efficiency_into_overall(overall_stats, sport)
        m._finalize_daily_result_cards(sport, daily_results)
        season_perf = m._build_season_performance_summary(overall_stats, _st_stats)
        roi_total = m.compute_roi_for_range(daily_results, None, None)

    # Shared display/fallback passes must not replace the pregame Efficiency
    # probability with a retrospective calculation or another model's value.
    _restore_saved_efficiency(daily_results)

    # ── tallies & ROI ────────────────────────────────────────────
    tally_bundle = m._compute_results_tally_bundle(
        daily_results,
        yesterday_dt,
        season_start_dt=season_start_dt,
        sport=sport,
    )
    daily_tally = tally_bundle['daily_tally']
    daily_tally_date = tally_bundle['daily_tally_date']
    daily_tally_games = tally_bundle['daily_tally_games']
    weekly_tally = tally_bundle['weekly_tally']
    weekly_tally_date_range = tally_bundle['weekly_tally_date_range']
    weekly_tally_games = tally_bundle['weekly_tally_games']
    weekly_start_dt = tally_bundle['weekly_start_dt']
    weekly_end_dt = tally_bundle['weekly_end_dt']
    results_stale_notice = tally_bundle['results_stale_notice']

    roi_daily = m.compute_roi_for_range(daily_results, yesterday_dt, yesterday_dt)
    roi_weekly = m.compute_roi_for_range(daily_results, weekly_start_dt, weekly_end_dt)
    if not snapshot_stats:
        roi_total = m.compute_roi_for_range(daily_results, None, None)
    roi_cards = m.build_roi_cards(roi_daily, roi_weekly, roi_total)

    # ── render ───────────────────────────────────────────────────
    _date_ctx = m._results_page_date_kwargs(daily_results, sorted_dates)

    rendered = m.render_template_string(
        m.DAILY_RESULTS_TEMPLATE,
        **m._results_page_meta(sport),
        page=sport, sport=sport, sport_info=m.SPORTS[sport],
        sport_bg_image=m.SPORT_BG_IMAGES.get(sport, ''),
        sport_seo_slug=m.SPORT_SEO_SLUGS.get(sport, sport.lower()),
        sport_results_slug=m._SPORT_RESULTS_SLUGS.get(sport, sport.lower() + '-results'),
        **_date_ctx,
        today_date=today_date, overall_stats=overall_stats,
        total_over=_ov, total_under=_un, total_games_ou=_gou,
        avg_total=_avg, ou_bench=_bench,
        spread_total_stats=_st_stats,
        season_perf=season_perf,
        daily_tally=daily_tally,
        daily_tally_date=daily_tally_date,
        daily_tally_games=daily_tally_games,
        weekly_tally=weekly_tally,
        weekly_tally_date_range=weekly_tally_date_range,
        weekly_tally_games=weekly_tally_games,
        roi_cards=roi_cards,
        results_stale_notice=results_stale_notice,
        results_snapshot_notice=None,
    )

    rendered += EFFICIENCY_RESULTS_MARKER

    # ── cache rendered HTML ──────────────────────────────────────
    if (
        not m._results_date_query_active()
        and m._daily_results_game_count(daily_results)
        and m._results_page_html_usable(rendered)
    ):
        m._trim_cache(
            m._SPORT_RESULTS_CACHE,
            m._SPORT_RESULTS_TTL_BY_SPORT.get(sport, 300),
            max_entries=50,
        )
        m._SPORT_RESULTS_CACHE[cache_key] = {'ts': _time.time(), 'html': rendered}

    return rendered
