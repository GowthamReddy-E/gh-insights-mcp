import httpx
import pytest
import respx

from gh_insights_mcp.client import GitHubClient, GitHubError, qpath
from gh_insights_mcp.tools._common import compact, error_excerpt, strip_timestamps
from tests.conftest import API, settings, user


def client(**kw) -> GitHubClient:
    return GitHubClient(settings(**kw))


def test_repo_validation_and_default_owner():
    c = client(default_owner="acme")
    assert c.repo("acme/api") == "/repos/acme/api"
    assert c.repo("api") == "/repos/acme/api"
    assert c.repo("https://github.com/acme/api.git") == "/repos/acme/api"
    for bad in ("../etc", "a/b/c", "acme/ap i", ""):
        with pytest.raises(GitHubError):
            c.repo(bad)


def test_allow_list_enforced():
    c = client(allowed_repos="acme/*")
    assert c.repo("acme/x")
    with pytest.raises(GitHubError, match="GITHUB_ALLOWED_REPOS"):
        c.repo("evil/x")


def test_qpath_rejects_traversal():
    assert qpath("src/a b.py") == "src/a%20b.py"
    with pytest.raises(GitHubError):
        qpath("src/../../x")


@respx.mock
async def test_auth_headers_and_pagination():
    route = respx.get(f"{API}/repos/o/r/issues")
    route.side_effect = [
        httpx.Response(200, json=[{"n": 1}, {"n": 2}],
                       headers={"link": f'<{API}/repos/o/r/issues?page=2>; rel="next"'}),
        httpx.Response(200, json=[{"n": 3}]),
    ]
    c = client()
    items, more = await c.paginate("/repos/o/r/issues", limit=10)
    assert [i["n"] for i in items] == [1, 2, 3] and more is False
    req = route.calls[0].request
    assert req.headers["authorization"] == "Bearer test-token"
    assert req.headers["x-github-api-version"] == "2022-11-28"
    assert req.url.params["per_page"] == "10"


@respx.mock
async def test_pagination_stops_at_limit():
    respx.get(f"{API}/x").mock(return_value=httpx.Response(
        200, json=[{"n": i} for i in range(5)],
        headers={"link": f'<{API}/x?page=2>; rel="next"'}))
    items, more = await client().paginate("/x", limit=3)
    assert len(items) == 3 and more is True


@respx.mock
@pytest.mark.parametrize(("status", "headers", "body", "expect"), [
    (404, {}, {"message": "Not Found"}, "no access"),
    (401, {}, {"message": "Bad credentials"}, "GITHUB_TOKEN"),
    (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "0"}, {"message": "API rate"},
     "rate limit exhausted"),
    (403, {"x-accepted-github-permissions": "issues=write"}, {"message": "Forbidden"},
     "needs: issues=write"),
    (422, {}, {"message": "Validation Failed",
               "errors": [{"field": "title", "code": "missing_field"}]}, "title missing_field"),
])
async def test_error_messages(status, headers, body, expect):
    respx.get(f"{API}/x").mock(return_value=httpx.Response(status, json=body, headers=headers))
    with pytest.raises(GitHubError) as e:
        await client().get_json("/x")
    assert expect in str(e.value)
    assert "test-token" not in str(e.value)


@respx.mock
async def test_secondary_rate_limit_retries_once(monkeypatch):
    import gh_insights_mcp.client as mod

    async def no_sleep(_):
        return None
    monkeypatch.setattr(mod.asyncio, "sleep", no_sleep)
    route = respx.get(f"{API}/x")
    route.side_effect = [httpx.Response(429, headers={"retry-after": "1"}),
                         httpx.Response(200, json={"ok": True})]
    assert await client().get_json("/x") == {"ok": True}
    assert route.call_count == 2


@respx.mock
async def test_etag_cache_and_write_clears_it():
    c = client(cache_ttl=60)
    route = respx.get(f"{API}/x")
    route.side_effect = [httpx.Response(200, json={"v": 1}, headers={"etag": '"abc"'}),
                         httpx.Response(304)]
    assert await c.get_json("/x") == {"v": 1}
    for key, (_, etag, data) in list(c._cache.items()):  # expire it (no clock dependence)
        c._cache[key] = (0.0, etag, data)
    assert await c.get_json("/x") == {"v": 1}  # 304 -> served from cache
    assert route.calls[1].request.headers["if-none-match"] == '"abc"'
    respx.post(f"{API}/y").mock(return_value=httpx.Response(201, json={}))
    await c.post("/y", {})
    assert c._cache == {}


@respx.mock
async def test_ttl_cache_skips_request():
    c = client(cache_ttl=60)
    route = respx.get(f"{API}/x").mock(return_value=httpx.Response(200, json={"v": 1}))
    await c.get_json("/x")
    await c.get_json("/x")
    assert route.call_count == 1


@respx.mock
async def test_graphql_errors():
    respx.post(f"{API}/graphql").mock(return_value=httpx.Response(
        200, json={"errors": [{"message": "Could not resolve"}], "data": None}))
    with pytest.raises(GitHubError, match="Could not resolve"):
        await client().graphql("query{x}")


@respx.mock
async def test_github_app_auth(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    tok = respx.post(f"{API}/app/installations/7/access_tokens").mock(return_value=httpx.Response(
        201, json={"token": "ghs_inst", "expires_at": "2099-01-01T00:00:00Z"}))
    api = respx.get(f"{API}/x").mock(return_value=httpx.Response(200, json={}))
    c = GitHubClient(settings(token=None, app_id="123", app_private_key=pem,
                              app_installation_id=7))
    await c.get_json("/x")
    await c.get_json("/x", cache=False)
    assert tok.call_count == 1  # token reused until it nearly expires
    assert api.calls[0].request.headers["authorization"] == "Bearer ghs_inst"
    assert tok.calls[0].request.headers["authorization"].startswith("Bearer ey")


def test_compact_shrinks_github_payloads():
    data = {"user": user("jane"), "node_id": "abc", "comments_url": "https://api.github.com/x",
            "url": "https://api.github.com/repos/o/r/issues/1", "html_url": "https://github.com/x",
            "body": None, "labels": [], "reactions": {"total_count": 2, "+1": 2, "heart": 0},
            "license": {"spdx_id": "MIT", "name": "MIT License"}}
    assert compact(data) == {"user": "jane", "html_url": "https://github.com/x", "labels": [],
                             "reactions": {"+1": 2}, "license": "MIT"}


def test_error_excerpt_prefers_actions_error_markers():
    log = "\n".join(["2026-01-01T00:00:00.0000000Z step"] * 50
                    + ["2026-01-01T00:00:00.0000000Z ##[error]Process completed with exit code 1"]
                    + ["ok"] * 5)
    lines = strip_timestamps(log)
    assert lines[0] == "step"
    blocks = error_excerpt(lines, context=1)
    assert len(blocks) == 1 and "##[error]Process completed" in blocks[0]["text"]


def test_body_text_drops_template_comments():
    from gh_insights_mcp.tools._common import body_text

    body = "<!-- fill this in\nplease -->\nFixes #1\n\n\n\n<!-- hidden -->Done"
    assert body_text(body) == "Fixes #1\n\nDone"
    assert body_text(None) == ""


def test_logs_lose_color_codes():
    assert strip_timestamps("2026-01-01T00:00:00.1Z \x1b[36;1mrun\x1b[0m") == ["run"]


def test_run_prs_keeps_only_this_repos_prs():
    from gh_insights_mcp.tools._shapes import run_prs

    own = "https://api.github.com/repos/cli/cli"
    run = {"repository": {"url": own}, "pull_requests": [
        {"number": 5, "base": {"repo": {"url": own}}},
        {"number": 1, "base": {"repo": {"url": "https://api.github.com/repos/fork/cli"}}}]}
    assert run_prs(run) == [5]


@respx.mock
async def test_missing_scope_named_even_on_404():
    respx.post(f"{API}/gists").mock(return_value=httpx.Response(
        404, json={"message": "Not Found"},
        headers={"x-accepted-oauth-scopes": "gist", "x-oauth-scopes": "repo, admin:org"}))
    with pytest.raises(GitHubError) as e:
        await client().post("/gists", {})
    assert "token lacks the scope: needs gist, has admin:org, repo" in str(e.value)


@respx.mock
async def test_gist_scope_hint_when_github_sends_no_accepted_scopes():
    respx.post(f"{API}/gists").mock(return_value=httpx.Response(
        404, json={"message": "Not Found"},
        headers={"x-accepted-oauth-scopes": "", "x-oauth-scopes": "repo"}))
    with pytest.raises(GitHubError, match="needs gist, has repo"):
        await client().post("/gists", {})
