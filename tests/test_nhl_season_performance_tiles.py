from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sport_variants.nhl.isolate_checker_fixes import nhl_fill_season_performance_tiles


BLANK = """
<h2>Season Performance</h2>
<div class="roi-grid">
    <div>Moneyline (Takedown)</div>
    <div>58.0%</div>
    <div>325-235</div>
    <div style="font-size:0.8em;opacity:0.85;margin-bottom:4px;color:#334155;">Spread (XSharp)</div>
    <div style="font-size:1.5em;color:#94a3b8;">—</div>
    <div style="font-size:0.85em;color:#64748b;">not graded yet</div>
    <div style="font-size:0.8em;opacity:0.85;margin-bottom:4px;color:#334155;">O/U (XSharp)</div>
    <div style="font-size:1.5em;color:#94a3b8;">—</div>
    <div style="font-size:0.85em;color:#64748b;">not graded yet</div>
</div>
<div class="daily-tally-card" data-model-market="Spread" data-model-name="Prediction Lab"><div class="daily-model">Prediction Lab Spread</div><div class="daily-acc">61.8%</div><div class="daily-rec">188-116</div></div>
<div class="daily-tally-card" data-model-market="Spread" data-model-name="XSharp"><div class="daily-model">XSharp Spread</div><div class="daily-acc">64.6%</div><div class="daily-rec">181-99</div></div>
<div class="daily-tally-card" data-model-market="Total" data-model-name="Prediction Lab"><div class="daily-model">Prediction Lab Over/Under</div><div class="daily-acc">55.4%</div><div class="daily-rec">148-119</div></div>
<div class="daily-tally-card" data-model-market="Total" data-model-name="XSharp"><div class="daily-model">XSharp Over/Under</div><div class="daily-acc">57.1%</div><div class="daily-rec">97-73</div></div>
<h3>Moneyline Accuracy by Model</h3>
"""


def test_nhl_season_performance_tiles_use_graded_cards():
    filled = nhl_fill_season_performance_tiles(BLANK)
    assert "not graded yet" not in filled
    assert "Spread (XSharp)" in filled
    assert "64.6%" in filled
    assert "181-99" in filled
    assert "O/U (XSharp)" in filled
    assert "57.1%" in filled
    assert "97-73" in filled
    assert "325-235" in filled


def test_nhl_season_performance_fill_leaves_other_html_alone():
    html = "<h2>Season Performance</h2><p>not graded yet</p>"
    assert nhl_fill_season_performance_tiles(html) == html
