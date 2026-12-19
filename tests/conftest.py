import json

import pytest
from mcp import Client

from gh_insights_mcp.config import Settings
from gh_insights_mcp.server import create_server

API = "https://api.github.com"
GQL = "https://api.github.com/graphql"


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    """Never read the developer's .env / GITHUB_* vars or write their real audit log."""
    import os

    for k in list(os.environ):
        if k.startswith("GITHUB_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("GITHUB_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.chdir(tmp_path)
    return tmp_path / "audit.jsonl"


def settings(**kw) -> Settings:
    kw.setdefault("token", "test-token")
    kw.setdefault("cache_ttl", 0)
    return Settings(_env_file=None, **kw)


def server(**kw):
    return create_server(settings(**kw))


async def call(name: str, args: dict | None = None, **kw):
    async with Client(server(**kw)) as c:
        r = await c.call_tool(name, args or {})
    if r.is_error:
        raise AssertionError(r.content[0].text)
    sc = r.structured_content
    if sc is not None:
        return sc.get("result", sc) if set(sc) == {"result"} else sc
    text = r.content[0].text
    return json.loads(text) if text[:1] in "[{" else text


async def call_error(name: str, args: dict | None = None, **kw) -> str:
    async with Client(server(**kw)) as c:
        r = await c.call_tool(name, args or {})
    assert r.is_error, "expected an error"
    return r.content[0].text


async def tool_names(**kw) -> set[str]:
    async with Client(server(**kw)) as c:
        return {t.name for t in (await c.list_tools()).tools}


def user(login: str) -> dict:
    return {"login": login, "id": 1, "type": "User", "avatar_url": "https://a", "node_id": "x",
            "url": f"{API}/users/{login}", "html_url": f"https://github.com/{login}"}
