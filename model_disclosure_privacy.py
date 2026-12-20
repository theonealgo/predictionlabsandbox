"""Remove unauthorized model explanations; leave numbers and history intact."""
import re

_LABEL = re.compile(
    r'(<div\b[^>]*class="[^"]*\b(?:pc-name|pick-conf-title)\b[^"]*"[^>]*>[^<]*</div>)'
    r'(?:\s*<button\b[^>]*(?:pl-info-btn|data-pl-info-tip)[^>]*>.*?</button>)+',
    re.I | re.S,
)
_EXPECTED_GOALS_METHOD = re.compile(
    r'<button\b[^>]*(?:title|data-tip|data-pl-info-tip|aria-label)="'
    r'Prediction Lab expected goals from\b[^"]*"[^>]*>.*?</button>',
    re.I | re.S,
)
_NESTED = re.compile(
    r'(<div\b[^>]*class="[^"]*\bpc-name\b[^"]*"[^>]*>[^<]*)'
    r'<button\b[^>]*(?:pl-info-btn|data-pl-info-tip)[^>]*>.*?</button>',
    re.I | re.S,
)
_LEGEND = re.compile(
    r'<div\b[^>]*(?:class="[^"]*\bpl-soccer-model-taxonomy\b[^"]*"|'
    r'data-pl-soccer-model-taxonomy="1")[^>]*>.*?</div>',
    re.I | re.S,
)


def strip_model_disclosures(html):
    if not html:
        return html
    html = _EXPECTED_GOALS_METHOD.sub("", html)
    if "pc-name" not in html and "pl-soccer-model-taxonomy" not in html:
        return html
    html = _LEGEND.sub("", html)
    html = _LABEL.sub(lambda match: match[1], html)
    html = _NESTED.sub(lambda match: match[1], html)
    def label_attributes(match):
        return re.sub(r'\s+(?:title|data-tip|data-pl-info-tip|aria-label)="[^"]*"', "", match[0], flags=re.I)
    return re.sub(r'<div\b[^>]*class="[^"]*\bpc-name\b[^"]*"[^>]*>',
                  label_attributes, html, flags=re.I)


def install(app):
    from flask import request
    def remove_model_explanations(response):
        if response.status_code != 200 or response.mimetype != "text/html" or response.headers.get("Content-Encoding"):
            return response
        path = request.path
        if not (re.fullmatch(r"/(?:classic/)?[a-z]+-(?:picks|predictions|results)/?", path)
                or re.fullmatch(r"/sport/[A-Za-z]+/(?:predictions|results)/?", path)):
            return response
        # Dogs is deliberately outside this surface.
        if path.rstrip("/") in ("/dogs-picks", "/classic/dogs-picks"):
            return response
        original = response.get_data(as_text=True)
        fixed = strip_model_disclosures(original)
        if fixed != original:
            response.set_data(fixed)
        return response
    # Run after existing HTML repair hooks so none can re-inject the controls.
    app.after_request_funcs.setdefault(None, []).insert(0, remove_model_explanations)
