"""Async wrapper around the GitHub REST (v3) and GraphQL (v4) APIs.

Handles auth (PAT or GitHub App), pagination, rate limits, ETag + TTL caching of reads, and
turns HTTP errors into messages the model can act on.
"""

from __future__ import annotations

import asyncio
import copy
import datetime as dt
import re
import ssl
import time
from typing import Any
from urllib.parse import quote

import httpx
import truststore
from mcp.server.mcpserver.exceptions import ToolError

from gh_insights_mcp import __version__
from gh_insights_mcp.config import Settings

API_VERSION = "2022-11-28"
MAX_RETRY_AFTER_SECONDS = 20
_REPO_RX = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
_OWNER_RX = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


class GitHubError(ToolError):
    """An expected failure (HTTP error, bad input). Subclasses ToolError so the message is shown
    to the model instead of a generic 'Error executing tool'."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def q(segment: str | int) -> str:
    """Quote one URL path segment."""
    return quote(str(segment), safe="")


def qpath(path: str) -> str:
    """Quote a file path, keeping the slashes."""
    path = path.strip("/")
    if ".." in path.split("/"):
        raise GitHubError(f"Invalid path {path!r}")
    return quote(path, safe="/")


def _is_tls_error(exc: BaseException) -> bool:
    err: BaseException | None = exc
    while err is not None:
        msg = str(err).lower()
        if isinstance(err, ssl.SSLError) or "certificate" in msg or "ssl" in msg:
            return True
        err = err.__cause__ or err.__context__
    return False


def build_ssl_verify(settings: Settings) -> ssl.SSLContext | bool:
    if not settings.verify_ssl:
        return False
    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if settings.ca_bundle:
        ctx.load_verify_locations(cafile=str(settings.ca_bundle))
    return ctx


def _next_link(link_header: str | None) -> str | None:
    if not link_header:
        return None
    for part in link_header.split(","):
        m = re.search(r'<([^>]+)>;\s*rel="next"', part)
        if m:
            return m.group(1)
    return None


class GitHubClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._base_url = settings.api_base
        self._cache: dict[tuple, tuple[float, str | None, Any]] = {}
        self._app_token: tuple[str, float] | None = None
        self._app_lock = asyncio.Lock()
        self._viewer: str | None = None
        self.rate_limit: dict[str, Any] = {}
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": f"gh-insights-mcp/{__version__}",
            },
            verify=build_ssl_verify(settings),
            timeout=settings.timeout,
            follow_redirects=True,  # logs/artifacts redirect to blob storage; httpx drops auth
        )

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def web_url(self) -> str:
        return self.settings.web_base

    async def close(self) -> None:
        await self._client.aclose()

    # ---- repo helpers -------------------------------------------------------------------------

    def repo(self, repo: str) -> str:
        """Validate 'owner/name' (or 'name' with GITHUB_DEFAULT_OWNER) against the allow-list and
        return the API path prefix '/repos/owner/name'."""
        repo = repo.strip().strip("/")
        if repo.startswith(("https://", "http://")):
            parts = repo.split("/")
            repo = "/".join(parts[3:5])
        repo = repo.removesuffix(".git")
        if "/" not in repo and self.settings.default_owner:
            repo = f"{self.settings.default_owner}/{repo}"
        if not _REPO_RX.match(repo):
            raise GitHubError(f"Invalid repository {repo!r}; use 'owner/name'.")
        if not self.settings.repo_allowed(repo):
            raise GitHubError(f"Repository {repo!r} is not in GITHUB_ALLOWED_REPOS.")
        owner, name = repo.split("/")
        return f"/repos/{q(owner)}/{q(name)}"

    @staticmethod
    def owner(owner: str) -> str:
        owner = owner.strip()
        if not _OWNER_RX.match(owner):
            raise GitHubError(f"Invalid owner/org name {owner!r}")
        return q(owner)

    # ---- auth ---------------------------------------------------------------------------------

    async def _auth_header(self) -> str:
        s = self.settings
        if s.token and s.token.get_secret_value():
            return f"Bearer {s.token.get_secret_value()}"
        async with self._app_lock:
            if self._app_token and self._app_token[1] - time.time() > 300:
                return f"Bearer {self._app_token[0]}"
            import jwt  # pyjwt, only needed for GitHub App auth

            now = int(time.time())
            app_jwt = jwt.encode({"iat": now - 60, "exp": now + 540, "iss": s.app_id},
                                 s.private_key_pem(), algorithm="RS256")
            resp = await self._send(
                "POST", f"/app/installations/{s.app_installation_id}/access_tokens",
                headers={"Authorization": f"Bearer {app_jwt}"},
            )
            data = resp.json()
            expires = dt.datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
            self._app_token = (data["token"], expires.timestamp())
            return f"Bearer {data['token']}"

    # ---- core request -------------------------------------------------------------------------

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(2):
            try:
                resp = await self._client.request(method, url, **kwargs)
            except httpx.ConnectError as e:
                if _is_tls_error(e):
                    raise GitHubError(
                        f"TLS certificate of {self._base_url} is not trusted. Install your "
                        "company CA in the OS trust store, set GITHUB_CA_BUNDLE, or (last resort) "
                        "GITHUB_VERIFY_SSL=false."
                    ) from e
                raise GitHubError(f"Cannot reach GitHub at {self._base_url} ({e}). For GitHub "
                                  "Enterprise, check your VPN and GITHUB_API_URL.") from e
            except httpx.TimeoutException as e:
                raise GitHubError(f"Timed out talking to {self._base_url} ({e})") from e
            self._track_rate_limit(resp)
            wait = self._retry_after(resp) if attempt == 0 else None
            if wait is not None:
                await asyncio.sleep(wait)
                continue
            break
        if resp.status_code >= 400:
            raise self._error(method, url, resp)
        return resp

    async def request(self, method: str, path: str, /, *, accept: str | None = None,
                      **kwargs: Any) -> httpx.Response:
        headers = dict(kwargs.pop("headers", None) or {})
        headers["Authorization"] = await self._auth_header()
        if accept:
            headers["Accept"] = accept
        if method != "GET":
            self._cache.clear()  # anything may have changed
        return await self._send(method, path, headers=headers, **kwargs)

    def _track_rate_limit(self, resp: httpx.Response) -> None:
        h = resp.headers
        if "x-ratelimit-remaining" in h:
            self.rate_limit = {
                "limit": int(h.get("x-ratelimit-limit", 0)),
                "remaining": int(h["x-ratelimit-remaining"]),
                "reset": int(h.get("x-ratelimit-reset", 0)),
                "resource": h.get("x-ratelimit-resource"),
            }

    @staticmethod
    def _retry_after(resp: httpx.Response) -> float | None:
        """Seconds to wait before one retry of a secondary-rate-limited request, else None."""
        if resp.status_code not in (403, 429):
            return None
        ra = resp.headers.get("retry-after")
        if ra and ra.isdigit() and int(ra) <= MAX_RETRY_AFTER_SECONDS:
            return float(ra)
        return None

    def _error(self, method: str, url: str, resp: httpx.Response) -> GitHubError:
        status = resp.status_code
        path = url.removeprefix(self._base_url).split("?", 1)[0]
        try:
            body = resp.json()
        except ValueError:
            body = {}
        msg = body.get("message", "") if isinstance(body, dict) else ""
        details = ""
        if isinstance(body, dict) and body.get("errors"):
            errs = body["errors"]
            details = "; ".join(
                (e.get("message") or f"{e.get('field')} {e.get('code')}")
                if isinstance(e, dict) else str(e) for e in errs
            )
        hint = ""
        h = resp.headers
        need_scopes = [x.strip() for x in (h.get("x-accepted-oauth-scopes") or "").split(",")
                       if x.strip()]
        if not need_scopes and method != "GET":  # GitHub leaves the header empty for these
            if path.startswith("/gists"):
                need_scopes = ["gist"]
            elif "/contents/.github/workflows/" in path:
                need_scopes = ["workflow"]
        have_scopes = {x.strip() for x in (h.get("x-oauth-scopes") or "").split(",")
                       if x.strip()}
        missing_scope = ("x-oauth-scopes" in h and need_scopes
                         and not have_scopes.intersection(need_scopes))
        if missing_scope and status in (403, 404):
            # classic PATs: GitHub answers 404 (not 403) when the token lacks the scope
            hint = (f" (token lacks the scope: needs {' or '.join(need_scopes)}, has "
                    f"{', '.join(sorted(have_scopes)) or 'none'})")
        elif status == 401:
            hint = " (token missing, expired or revoked; check GITHUB_TOKEN)"
        elif status in (403, 429) and h.get("x-ratelimit-remaining") == "0":
            reset = int(h.get("x-ratelimit-reset", "0") or 0)
            wait = max(0, reset - int(time.time()))
            hint = f" (rate limit exhausted; resets in {wait // 60}m{wait % 60}s)"
        elif status in (403, 429) and "secondary rate limit" in msg.lower():
            hint = " (secondary rate limit; slow down and retry in a minute)"
        elif status == 403:
            need = h.get("x-accepted-github-permissions") or h.get("x-accepted-oauth-scopes")
            hint = (f" (token lacks permission; needs: {need})" if need
                    else " (token lacks permission for this)")
        elif status == 404:
            hint = (" (not found, or the token has no access to it; private repos return 404 "
                    "without access)")
        elif status == 409:
            hint = " (conflict: e.g. merge conflict, empty repo, or outdated sha)"
        elif status == 422:
            hint = " (validation failed)"
        text = f"{method} {path} failed: {status}{hint}"
        if msg:
            text += f": {msg}"
        if details:
            text += f" [{details}]"
        return GitHubError(text[:1000], status=status, body=resp.text[:2000])

    # ---- convenience --------------------------------------------------------------------------

    async def get_json(self, path: str, /, *, cache: bool = True, accept: str | None = None,
                       **params: Any) -> Any:
        """GET JSON. Reads are cached for GITHUB_CACHE_TTL seconds and then revalidated with
        ETags (a 304 does not count against the rate limit). Writes clear the cache."""
        params = {k: v for k, v in params.items() if v is not None}
        key = (path, tuple(sorted(params.items())), accept)
        ttl = self.settings.cache_ttl if cache else 0
        hit = self._cache.get(key) if ttl > 0 else None
        if hit and hit[0] > time.monotonic():
            return copy.deepcopy(hit[2])
        headers = {"If-None-Match": hit[1]} if hit and hit[1] else {}
        resp = await self.request("GET", path, params=params or None, accept=accept,
                                  headers=headers)
        if resp.status_code == 304 and hit:
            data = hit[2]
        else:
            data = resp.json() if resp.content else None
        if ttl > 0:
            self._cache[key] = (time.monotonic() + ttl, resp.headers.get("etag") or
                                (hit[1] if hit else None), data)
            return copy.deepcopy(data)
        return data

    async def get_text(self, path: str, /, *, accept: str | None = None, **params: Any) -> str:
        params = {k: v for k, v in params.items() if v is not None}
        return (await self.request("GET", path, params=params or None, accept=accept)).text

    async def get_bytes(self, path: str, /, *, max_bytes: int, **params: Any) -> bytes:
        resp = await self.request("GET", path, params=params or None)
        if len(resp.content) > max_bytes:
            raise GitHubError(f"Download is {len(resp.content)} bytes, over the {max_bytes} "
                              "byte limit.")
        return resp.content

    async def paginate(self, path: str, /, *, limit: int = 30, item_key: str | None = None,
                       **params: Any) -> tuple[list[Any], bool]:
        """Follow `Link: rel=next` until `limit` items. Returns (items, truncated)."""
        limit = max(1, min(int(limit), 1000))
        params = {k: v for k, v in params.items() if v is not None}
        params["per_page"] = min(100, limit)
        items: list[Any] = []
        url: str | None = path
        first = True
        while url:
            resp = await self.request("GET", url, params=params if first else None)
            first = False
            data = resp.json()
            page = data.get(item_key, []) if item_key else data
            items.extend(page)
            url = _next_link(resp.headers.get("link"))
            if url and url.startswith(self._base_url):
                url = url[len(self._base_url):]
            if len(items) >= limit:
                return items[:limit], bool(url) or len(items) > limit
        return items, False

    async def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        resp = await self.request("POST", path, json=json, **kw)
        return resp.json() if resp.content else {}

    async def patch(self, path: str, json: Any = None, **kw: Any) -> Any:
        resp = await self.request("PATCH", path, json=json, **kw)
        return resp.json() if resp.content else {}

    async def put(self, path: str, json: Any = None, **kw: Any) -> Any:
        resp = await self.request("PUT", path, json=json, **kw)
        return resp.json() if resp.content else {}

    async def delete(self, path: str, json: Any = None, **kw: Any) -> Any:
        resp = await self.request("DELETE", path, json=json, **kw)
        return resp.json() if resp.content else {}

    async def graphql(self, query: str, variables: dict[str, Any] | None = None, *,
                      mutation: bool = False) -> dict:
        """Run a GraphQL query (or mutation). Raises GitHubError on GraphQL errors."""
        url = self.settings.graphql_endpoint
        headers = {"Authorization": await self._auth_header()}
        if mutation:
            self._cache.clear()
        resp = await self._send("POST", url, json={"query": query, "variables": variables or {}},
                                headers=headers)
        data = resp.json()
        if data.get("errors"):
            msgs = "; ".join(e.get("message", str(e)) for e in data["errors"])
            if not data.get("data"):
                if any(e.get("type") == "INSUFFICIENT_SCOPES" for e in data["errors"]):
                    msgs = "(token lacks a scope; for Projects add 'read:project' or "\
                           "'project') " + msgs
                raise GitHubError(f"GraphQL error: {msgs}"[:1000])
        return data.get("data") or {}

    async def viewer(self) -> str:
        """Login of the authenticated user (cached)."""
        if self._viewer is None:
            if self.settings.token:
                self._viewer = (await self.get_json("/user"))["login"]
            else:  # GitHub App installation tokens have no /user
                self._viewer = f"app:{self.settings.app_id}"
        return self._viewer
