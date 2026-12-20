"""Passthrough to any GitHub REST endpoint or GraphQL query, for features without a dedicated
tool (Packages, Codespaces, Copilot, billing, interaction limits, ...). Same auth, allow-list,
read-only mode and output bounds as every other tool."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubClient, GitHubError
from gh_insights_mcp.tools._common import MAX_TEXT_CHARS, Registrar, clamp, gh, truncate

_REPO_PATH_RX = re.compile(r"^/repos/([^/]+)/([^/?#]+)")
# Paths that never touch a specific repo, allowed even with GITHUB_ALLOWED_REPOS set (GET only)
_SAFE_GET = ("/user", "/rate_limit", "/meta", "/emojis", "/octocat", "/zen", "/versions")
_COMMENTS_RX = re.compile(r"#[^\n]*")
_STRINGS_RX = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\])*"')
_WRITE_OP_RX = re.compile(r"(^|[\s}])(mutation|subscription)(?=[\s({])")


def api_path(c: GitHubClient, path: str, method: str = "GET") -> str:
    """Validate a REST path: relative to the API base (a full URL on the same host is accepted),
    no traversal, repo paths checked against GITHUB_ALLOWED_REPOS."""
    p = path.strip()
    if p.startswith(c.base_url):
        p = p[len(c.base_url):]
    if re.match(r"^[a-z][a-z0-9+.-]*:", p, re.IGNORECASE):
        raise GitHubError(f"Only paths on {c.base_url} are allowed, e.g. '/repos/o/r/topics'.")
    if not p.startswith("/"):
        p = "/" + p
    if "?" in p or "#" in p:
        raise GitHubError("Pass query parameters in 'params', not in the path.")
    if p.startswith("//") or "\\" in p or any(s in ("..", ".") for s in p.split("/")) \
            or re.search(r"\s|%2e|%2f", p, re.IGNORECASE):
        raise GitHubError(f"Invalid API path {path!r}.")
    m = _REPO_PATH_RX.match(p)
    if m:
        c.repo(f"{m.group(1)}/{m.group(2)}")  # validates and enforces the allow-list
    elif c.settings.allowed_repo_patterns and not (method == "GET" and p in _SAFE_GET):
        raise GitHubError("With GITHUB_ALLOWED_REPOS set, the API passthrough only reaches "
                          "/repos/<allowed repo>/... paths.")
    return p


def _is_write_operation(query: str) -> bool:
    stripped = _STRINGS_RX.sub('""', _COMMENTS_RX.sub("", query))
    return bool(_WRITE_OP_RX.search(stripped))


def _bounded(data: Any, max_items: int, max_chars: int) -> dict:
    out: dict[str, Any] = {}
    if isinstance(data, list) and len(data) > max_items:
        out["truncated_items"] = f"showing {max_items} of {len(data)}+; use params per_page/page"
        data = data[:max_items]
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if len(text) > max_chars:
        out["data_text"] = truncate(text, max_chars)
        out["note"] = "Output too large: narrowed to text. Ask for fewer fields or items."
    else:
        out["data"] = data
    return out


def _check_graphql_allowed(c: GitHubClient) -> None:
    if c.settings.allowed_repo_patterns:
        raise GitHubError("Raw GraphQL is disabled while GITHUB_ALLOWED_REPOS is set (it can "
                          "reach any repo). Use the dedicated tools or the REST passthrough.")


def register(t: Registrar) -> None:
    @t.read
    async def github_api_get(ctx: Context, path: str, params: dict[str, Any] | None = None,
                             max_items: int = 50, max_chars: int = MAX_TEXT_CHARS) -> dict:
        """GET any GitHub REST endpoint, for features without a dedicated tool. path is relative
        to the API, e.g. path='/repos/o/r/topics', or path='/orgs/acme/packages' with
        params={"package_type": "container"}. Prefer the dedicated
        tools: their output is smaller and they handle pagination."""
        c = gh(ctx)
        p = api_path(c, path, "GET")
        resp = await c.request("GET", p, params=params or None)
        ctype = resp.headers.get("content-type", "")
        data: Any = resp.json() if resp.content and "json" in ctype else (
            resp.text if resp.content else None)
        return {"status": resp.status_code,
                **_bounded(data, clamp(max_items, 1, 300), clamp(max_chars, 1000, 100_000))}

    @t.destructive
    async def github_api_request(ctx: Context, method: Literal["POST", "PUT", "PATCH", "DELETE"],
                                 path: str, body: dict[str, Any] | list[Any] | None = None,
                                 params: dict[str, Any] | None = None) -> dict:
        """Call any GitHub REST endpoint that changes something (POST/PUT/PATCH/DELETE), for
        features without a dedicated tool. Can do anything the token allows, including
        irreversible changes: say exactly what will happen and confirm with the user first."""
        c = gh(ctx)
        p = api_path(c, path, method)
        kw: dict[str, Any] = {"params": params or None}
        if body is not None:
            kw["json"] = body
        resp = await c.request(method, p, **kw)
        data: Any = None
        if resp.content:
            try:
                data = resp.json()
            except ValueError:
                data = resp.text
        return {"status": resp.status_code, **_bounded(data, 50, MAX_TEXT_CHARS)}

    @t.read
    async def github_graphql(ctx: Context, query: str, variables: dict[str, Any] | None = None,
                             max_chars: int = MAX_TEXT_CHARS) -> dict:
        """Run a read-only GitHub GraphQL query (no mutations), for data the REST API and the
        dedicated tools don't expose well. Ask only for the fields you need and use first:N."""
        c = gh(ctx)
        _check_graphql_allowed(c)
        if _is_write_operation(query):
            raise GitHubError("Mutations are not allowed here; use github_graphql_mutation.")
        data = await c.graphql(query, variables or {})
        return _bounded(data, 300, clamp(max_chars, 1000, 100_000))

    @t.destructive
    async def github_graphql_mutation(ctx: Context, query: str,
                                      variables: dict[str, Any] | None = None) -> dict:
        """Run a GitHub GraphQL mutation, for changes without a dedicated tool. Confirm with
        the user first: say exactly what it will change."""
        c = gh(ctx)
        _check_graphql_allowed(c)
        if not _is_write_operation(query):
            raise GitHubError("This is not a mutation; use github_graphql for queries.")
        data = await c.graphql(query, variables or {}, mutation=True)
        return _bounded(data, 300, MAX_TEXT_CHARS)
