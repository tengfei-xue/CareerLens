"""Retired discovery endpoints cannot reach an external provider."""

import pytest
from cr_api import main
from fastapi.testclient import TestClient
from test_api import local_headers as local_headers
from test_api import research_settings


@pytest.mark.parametrize("path", ["/v1/roles/discover", "/v1/roles/discover/save"])
def test_retired_discovery_returns_gone(path, local_headers):
    with TestClient(main.create_app(research_settings())) as client:
        result = client.post(path, headers=local_headers, json={"provider_id": "123"})
    assert result.status_code == 410
    assert result.headers["cache-control"] == "private, no-store"
    assert result.json()["error"]["code"] == "ROLE_DISCOVERY_RETIRED"
