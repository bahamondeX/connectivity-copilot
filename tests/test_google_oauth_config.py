import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("oauth_upload", Path("scripts/upload_google_oauth.py"))
oauth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oauth)


def test_only_approved_project_client_and_exact_redirect_can_reach_the_secret():
    web = {
        "project_id": oauth.PROJECT,
        "client_id": oauth.CLIENT,
        "redirect_uris": [oauth.REDIRECT],
        "client_secret": "opaque-test-value",
    }
    assert oauth.normalize({"web": web}) == {"client_id": oauth.CLIENT, "client_secret": "opaque-test-value"}
    for change in [
        {"client_id": "different-client"},
        {"project_id": "different-project"},
        {"redirect_uris": [oauth.REDIRECT, "https://attacker.invalid/"]},
        {"javascript_origins": ["https://attacker.invalid"]},
        {"client_secret": ""},
    ]:
        with pytest.raises(ValueError):
            oauth.normalize({"web": {**web, **change}})
    for payload in [[], {}, {"web": []}]:
        with pytest.raises(ValueError):
            oauth.normalize(payload)
