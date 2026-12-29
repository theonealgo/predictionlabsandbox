"""Polymarket Gamma + CLOB client for NCAAB and all other sports.

Gamma API (https://gamma-api.polymarket.com): discovers events and markets,
returns metadata including clobTokenIds, bestBid, bestAsk.
CLOB API (https://clob.polymarket.com): reads live market state (order book).

This client is designed as a POLYMARKET BACKUP FALLBACK for the existing
Kalshi/sportsbook odds chain. It is NOT exposed to end users except through
a discreet source note on the card (e.g. "Polymarket-derived, before fees").
No references to Polymarket appear in logs, comments, or user-facing text
beyond that source note.
"""

import json, subprocess, time, logging
from pathlib import Path

logger = logging.getLogger(__name__)

GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"

SPORTS = ("NCAAB", "NCAAF", "NCAAW", "NBA", "NHL", "MLB", "NFL", "WNBA", 
          "CFL", "SOCCER", "TENNIS", "UFC", "GOLF")


def _curl_gamma(path, params=None):
    base = "https://gamma-api.polymarket.com"
    url = base + path
    if params:
        qs = "&".join([f"{k}={v}" for k, v in params.items()])
        url += "?" + qs
    cmd = ["curl", "-sS", url]
    q = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if q.returncode != 0:
        return None
    try:
        return json.loads(q.stdout)
    except Exception:
        return None


def _curl_clob(path):
    url = CLOB_BASE + path
    cmd = ["curl", "-sS", url]
    q = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if q.returncode != 0:
        return None
    try:
        return json.loads(q.stdout)
    except Exception:
        return None


def gamma_get_events(sport=None, active=True, limit=100):
    params = {"active": "true", "limit": str(limit)}
    if sport:
        sport_map = {
            "NCAAB": "ncaab", "NCAAF": "ncaaf", "NCAAW": "ncaaw",
            "NBA": "nba", "NHL": "nhl", "MLB": "mlb", "NFL": "nfl",
            "WNBA": "wnba", "CFL": "cfl", "SOCCER": "soccer",
            "TENNIS": "tennis", "UFC": "mma", "GOLF": "golf",
        }
        sg = sport_map.get(sport, sport.lower())
        params["sport"] = sg
    return _curl_gamma("/events", params)


def gamma_get_market(event_id, market_idx=0):
    events = gamma_get_events(limit=10)
    for e in events:
        if str(e.get("id")) == str(event_id):
            if market_idx < len(e.get("markets", [])):
                return e["markets"][market_idx]
    return None


def clob_get_market(token_id):
    data = _curl_clob(f"/market/{token_id}")
    if data and "bid" in data and "ask" in data:
        return data
    return None


def polymarket_odds(sport, event_id=None):
    events = gamma_get_events(sport=sport, active=True, limit=50)
    
    if event_id:
        for e in events:
            if str(e.get("id")) == str(event_id):
                markets = e.get("markets", [])
                if markets:
                    m = markets[0]
                    bid = m.get("bestBid", 0)
                    ask = m.get("bestAsk", 1)
                    def price_to_american(p):
                        if p is None or p <= 0 or p >= 1:
                            return None
                        if p >= 0.5:
                            return int(-100 * p / (1 - p))
                        else:
                            return int(100 * (1 - p) / p)
                    away_ml = price_to_american(float(bid))
                    home_ml = price_to_american(float(ask))
                    return {
                        "away_ml": away_ml,
                        "home_ml": home_ml,
                        "source": "polymarket",
                        "raw": {
                            "bid_price": float(bid),
                            "ask_price": float(ask),
                            "bid_probability": float(bid),
                            "ask_probability": float(ask),
                            "clobTokenIds": m.get("clobTokenIds", []),
                            "market_question": m.get("question", ""),
                            "event_title": e.get("title", ""),
                        }
                    }
        
        for e in events:
            title = e.get("title", "").lower()
            sport_lower = sport.lower()
            if sport_lower in title or (sport == "NCAAB" and ("ncaab" in title.lower() or "college basketball" in title.lower())):
                markets = e.get("markets", [])
                if markets:
                    m = markets[0]
                    bid = m.get("bestBid", 0)
                    ask = m.get("bestAsk", 1)
                    def price_to_american(p):
                        if p is None or p <= 0 or p >= 1:
                            return None
                        if p >= 0.5:
                            return int(-100 * p / (1 - p))
                        else:
                            return int(100 * (1 - p) / p)
                    away_ml = price_to_american(float(bid))
                    home_ml = price_to_american(float(ask))
                    return {
                        "away_ml": away_ml,
                        "home_ml": home_ml,
                        "source": "polymarket",
                        "raw": {
                            "bid_price": float(bid),
                            "ask_price": float(ask),
                            "bid_probability": float(bid),
                            "ask_probability": float(ask),
                            "clobTokenIds": m.get("clobTokenIds", []),
                            "market_question": m.get("question", ""),
                            "event_title": e.get("title", ""),
                        }
                    }
    
    return {
        "away_ml": None,
        "home_ml": None,
        "source": "polymarket",
        "raw": {"note": "no polymarket data available for this sport/event"}
    }


def polymarket_fallback_odds(cards, sport):
    updated = []
    for card in cards or []:
        html = card.get("html") or ""
        event_ticker = card.get("event_ticker") or card.get("kalshi_event_ticker")
        card_date = card.get("date") or ""
        
        polymarket_info = {}
        if event_ticker:
            polymarket_info = polymarket_odds(sport, event_ticker)
        elif card_date:
            polymarket_info = polymarket_odds(sport)
        
        if polymarket_info.get("away_ml") is not None or polymarket_info.get("home_ml") is not None:
            away_ml = polymarket_info.get("away_ml")
            home_ml = polymarket_info.get("home_ml")
            updated_card = dict(card)
            updated_card["_polymarket_odds"] = {
                "away_ml": away_ml,
                "home_ml": home_ml,
                "source": "polymarket",
            }
        else:
            updated_card = dict(card)
            updated_card["_polymarket_odds"] = {
                "away_ml": None,
                "home_ml": None,
                "source": "polymarket",
                "note": "no viable Polymarket odds found"
            }
        
        updated.append(updated_card)
    
    return updated
