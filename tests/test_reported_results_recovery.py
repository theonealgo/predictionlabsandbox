import ast
from pathlib import Path
import re
from unittest.mock import Mock

import pytest

import results_roi
from tests.test_full_slate_market_integrity import extract

ROOT = Path(__file__).resolve().parents[1]
BOARD = (
    '<main><div id="pl-consensus-records"><h2>Consensus Based Records</h2>'
    '<p>Recorded results</p><table><tr><td>40-29</td></tr></table></div>'
    '<div id="pl-books-pl-records"><h2>PL vs Sportsbook</h2><p>Recorded results</p>'
    '<table><tr><td>179-88</td></tr></table></div>'
    '<div class="daily-rec">ROI +12.3%</div></main>'
)
PANEL = '<section id="published-results-roi"><h2>Model Results &amp; ROI</h2><table>N/A</table></section>'


def fallback():
    tree = ast.parse((ROOT / "isolate_checker_fixes.py").read_text())
    node = next(n for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "_FALLBACK_CONSENSUS" for t in n.targets))
    return ast.literal_eval(node.value)


@pytest.mark.parametrize("sport", ["NCAAB", "NFL"])
def test_reported_pages_do_not_receive_the_unwanted_extra_roi_table(monkeypatch, sport):
    report = Mock(side_effect=AssertionError("Do not append a new report"))
    monkeypatch.setattr(results_roi, "report", report)
    assert results_roi.augment(BOARD.replace("</main>", PANEL + "</main>"), sport, "unused") == BOARD
    report.assert_not_called()


def test_nfl_existing_headings_are_not_misread_as_missing():
    env = extract({"ensure_consensus_headings"}, "isolate_checker_fixes.py", {
        "re": re, "_FALLBACK_CONSENSUS": fallback(),
        "_insert_before_main_end": lambda html, extra: html.replace("</main>", extra + "</main>"),
    })
    assert env["ensure_consensus_headings"](BOARD) == BOARD


def test_nfl_duplicate_placeholder_charts_are_removed_not_real_results():
    original = BOARD.replace("</main>", fallback() + "</main>")
    cleaned = results_roi.augment(original, "NFL", "unused")
    assert cleaned == BOARD
    assert results_roi.augment(cleaned, "NFL", "unused") == cleaned


def test_only_broken_roi_redirect_labels_are_removed_not_numeric_roi():
    broken = '<div class="daily-rec">ROI see Model Results &amp; ROI below</div>'
    html = BOARD.replace("</main>", broken + PANEL + "</main>")
    assert results_roi.augment(html, "NFL", "unused") == BOARD


@pytest.mark.parametrize("sport", ["NCAAB", "NFL"])
def test_actual_saved_reported_page_is_cleaned_without_recalculating_models(monkeypatch, sport):
    path = ROOT / ".cache" / f"served_{sport}_.html"
    if not path.is_file():
        pytest.skip("Local customer-page capture is unavailable")
    html = path.read_text()
    monkeypatch.setattr(results_roi, "report", Mock(side_effect=AssertionError("No model/ROI rebuild")))
    cleaned = results_roi.cleanup_results_extras(html, sport)
    assert 'id="published-results-roi"' not in cleaned
    assert "see Model Results" not in cleaned
    if sport == "NFL":
        assert cleaned.count('id="pl-consensus-records"') == 1
        assert cleaned.count('id="pl-books-pl-records"') == 1
        assert "Model agreement on this results slate." not in cleaned
    assert results_roi.cleanup_results_extras(cleaned, sport) == cleaned
