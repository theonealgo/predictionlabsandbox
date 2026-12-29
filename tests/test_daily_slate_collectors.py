import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError, URLError

import pytest

import daily_slate_store as store
from tests.test_full_slate_market_integrity import extract


@pytest.mark.parametrize("filename,name,official", [
    ("tennis/espn_sync.py", "_fetch_json", False),
    ("ufc_pipeline/engine/fetch.py", "_http_json", False),
    ("iso_hub/golf_page.py", "_http_json", False),
    ("sport_variants/golf/iso_hub/golf_page.py", "_http_json", False),
    ("engines/cfl/engine/fetch.py", "_http_json", True),
    ("sport_variants/cfl/engines/cfl/engine/fetch.py", "_http_json", True),
])
def test_existing_collector_fetches_once_and_returns_same_data(filename, name, official):
    data = [] if official else {"events": []}
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(data).encode()
    fetch = Mock(return_value=response)
    request = lambda url, **kwargs: url
    namespace = {
        "Any": Any, "json": json, "urlopen": fetch, "Request": request,
        "urllib": SimpleNamespace(request=SimpleNamespace(Request=request, urlopen=fetch)),
        "ssl": SimpleNamespace(_create_unverified_context=lambda: None),
        "_CTX": None, "_HDR": {}, "_decode": lambda body: body.decode(),
        "_decode_body": lambda body: body, "_HTTP_TEXT_CACHE": {}, "_HTTP_TTL_S": 90,
        "OFFICIAL_ROUNDS_URL": "fixture",
        "HTTPError": HTTPError, "URLError": URLError,
    }
    env = extract({name}, filename, namespace)
    with patch.object(store, "safe_record") as normal, \
         patch.object(store, "safe_record_official_cfl") as cfl:
        assert env[name]("fixture") == data
    assert fetch.call_count == 1
    if official:
        cfl.assert_called_once_with(data)
        normal.assert_not_called()
    else:
        normal.assert_called_once_with("fixture", data)
        cfl.assert_not_called()
