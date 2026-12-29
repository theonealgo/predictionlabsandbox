"""Exact identity aliases, not fuzzy matches or renamed historical records."""

# ESPN summaries checked against both historical and upcoming events:
# 2517: 401812669 and 401919854; 524: 401826765 and 401923450.
_NCAAB = (
    ("Regis College Pride", "Regis Pride"),
    ("Fisher Eagles", "Fisher College Eagles"),
)


def names_for(sport, team):
    name = str(team or "").strip()
    if str(sport).upper() == "NCAAB":
        for group in _NCAAB:
            if name.casefold() in {item.casefold() for item in group}:
                return group
    return (name,)
