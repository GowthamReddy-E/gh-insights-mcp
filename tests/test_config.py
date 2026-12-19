import pytest
from pydantic import ValidationError

from gh_insights_mcp.config import Settings


def test_requires_auth():
    with pytest.raises(ValidationError, match="GITHUB_TOKEN"):
        Settings(_env_file=None)


def test_app_auth_needs_key_and_installation():
    with pytest.raises(ValidationError, match="PRIVATE_KEY"):
        Settings(_env_file=None, app_id="1", app_installation_id=2)
    with pytest.raises(ValidationError, match="INSTALLATION_ID"):
        Settings(_env_file=None, app_id="1", app_private_key="pem")


def test_unknown_toolset():
    with pytest.raises(ValidationError, match="Unknown GITHUB_TOOLSETS"):
        Settings(_env_file=None, token="t", toolsets="nope")


def test_presets_expand():
    s = Settings(_env_file=None, token="t", toolsets="review,issues")
    assert s.toolset_list == ["insights", "users", "code", "pulls", "reviews", "issues"]


def test_ghes_urls():
    s = Settings(_env_file=None, token="t", api_url="https://ghe.corp/api/v3/")
    assert s.api_base == "https://ghe.corp/api/v3"
    assert s.graphql_endpoint == "https://ghe.corp/api/graphql"
    assert s.web_base == "https://ghe.corp"
    d = Settings(_env_file=None, token="t")
    assert d.graphql_endpoint == "https://api.github.com/graphql"
    assert d.web_base == "https://github.com"


def test_allow_list():
    s = Settings(_env_file=None, token="t", allowed_repos="my-org/*, other/one")
    assert s.repo_allowed("My-Org/anything")
    assert s.repo_allowed("other/one")
    assert not s.repo_allowed("other/two")
    assert Settings(_env_file=None, token="t").repo_allowed("any/thing")


def test_env_vars(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "abc")
    monkeypatch.setenv("GITHUB_READ_ONLY", "true")
    s = Settings(_env_file=None)
    assert s.read_only and s.token.get_secret_value() == "abc"
