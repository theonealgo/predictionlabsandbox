"""Public editorial copy only; never changes archived articles or forecast ledgers."""
from copy import deepcopy
import re

_COMMERCIAL = re.compile(
    r"\b(?:sportsbooks?|bookmakers?|wagers?|wagering|parlays?|bankroll|gambling|betting|bets?|odds|ROI)\b"
    r"|over\s*/\s*under|point spreads?|run[- ]line", re.I,
)
_MODEL_LEAK = re.compile(
    r"win probability|sharp consensus|grinder2|takedown|xsharp|prediction lab|"
    r"projected score|projected total|model probability|model output|models split|"
    r"live card|%\s*win",
    re.I,
)
_PERCENT = re.compile(r"\d+(?:\.\d+)?\s*%")


def editorial_text(value):
    text = str(value or "")
    text = re.sub(r"Prediction,\s*Odds\s*&\s*Preview", "Game Preview", text, flags=re.I)
    text = re.sub(r"(?:,\s*(?:and\s+)?|\band\s+)?not betting advice", "", text, flags=re.I)
    text = re.sub(r"\b(?:moneyline)\b", "game outcome", text, flags=re.I)
    text = re.sub(r"\bpicks\b", "predictions", text, flags=re.I)
    text = re.sub(r"\bpick\b", "prediction", text, flags=re.I)
    text = re.sub(r"\bnot locks\b", "not certainties", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def paragraphs(values):
    if isinstance(values, str):
        values = [values]
    kept = []
    for value in values or []:
        clean = editorial_text(value)
        if not clean or _COMMERCIAL.search(clean) or _MODEL_LEAK.search(clean) or _PERCENT.search(clean):
            continue
        kept.append(clean)
    return kept


def _story(post):
    away = post.get("away") or post.get("away_team") or ""
    home = post.get("home") or post.get("home_team") or ""
    sport = post.get("sport_tag") or ""
    if post.get("kind") == "sports_news" or not away or not home:
        return []
    try:
        import blog_matchup_facts
        return [bit for bit in blog_matchup_facts.matchup_paragraphs(sport, away, home) if bit]
    except Exception:
        return []


def public_blog_post(original):
    from sport_blog_previews import coerce_sections
    from blog_urls import with_public_url, article_description
    post = with_public_url(deepcopy(original))
    sections = coerce_sections(post)
    for key in ("title", "seo_title", "excerpt", "meta_description"):
        if key in post:
            post[key] = editorial_text(post[key])
    away, home = post.get("away"), post.get("home")
    title = post.get("title") or ""
    if away and home and (_COMMERCIAL.search(title) or _MODEL_LEAK.search(title) or "Prediction" in title or "Odds" in title):
        post["title"] = f"{away} vs {home} — Game Preview"
        post["seo_title"] = post["title"]
    elif _COMMERCIAL.search(title):
        post["title"] = "Game Preview"
        post["seo_title"] = post["title"]
    post["body"] = paragraphs(post.get("body"))
    sections["intro"] = paragraphs(sections.get("intro"))
    sections["why"] = []
    sections["models"] = []
    sections["consensus"] = None
    sections["markets"] = {}
    sections["takeaway"] = ""
    sections["disclaimer"] = ""
    basketball_preview = post.get("kind") != "sports_news" and away and home and post.get("sport_tag") in (
        "NBA", "WNBA", "NCAAB", "NCAAW",
    )
    story = [] if basketball_preview else _story(post)
    sections["recent"] = story[:2]
    sections["injuries"] = story[2:]
    if basketball_preview:
        from blog_matchup_facts import concise_basketball_preview
        concise = concise_basketball_preview(
            post["sport_tag"], away, home, str(post.get("date") or "")[:10],
            sections.get("game_info"),
        )
        sections.update(concise)
        post["body"] = concise["intro"] + concise["recent"] + concise["analysis"]
        post["excerpt"] = concise["intro"][0]
        post["concise_preview"] = True
    excerpt = post.get("excerpt") or ""
    if _COMMERCIAL.search(excerpt) or _MODEL_LEAK.search(excerpt) or _PERCENT.search(excerpt):
        lead = " ".join(sections["intro"][:2])
        post["excerpt"] = lead or (f"{away} vs {home}." if away and home else "Game notes.")
    if _COMMERCIAL.search(post.get("meta_description", "")) or _MODEL_LEAK.search(post.get("meta_description", "")) or _PERCENT.search(post.get("meta_description", "")):
        post["meta_description"] = post["excerpt"][:155]
    post["meta_description"] = article_description(post)
    post["standfirst"] = post["meta_description"]
    for item in post.get("news_items") or []:
        item["topic"] = editorial_text(item.get("topic"))
    for item in post.get("related") or []:
        item["title"] = editorial_text(item.get("title"))
    return post
