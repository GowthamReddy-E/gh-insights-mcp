"""Shared helpers for tool modules: registration, compact output, fan-out, log parsing."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import functools
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, TypeVar

from mcp.server.mcpserver import Context, MCPServer
from mcp_types import ToolAnnotations

from gh_insights_mcp.audit import AuditLog
from gh_insights_mcp.client import GitHubClient, GitHubError

MAX_TEXT_CHARS = 20_000
MAX_PARALLEL_REQUESTS = 8
MIN_POLL_SECONDS = 2.0
DEFAULT_POLL_SECONDS = 10.0
MAX_WAIT_SECONDS = 1800

_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)
_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)

T = TypeVar("T")


def gh(ctx: Context) -> GitHubClient:
    """The shared GitHubClient from the server lifespan context."""
    return ctx.request_context.lifespan_context.github


def truncate(text: str, max_chars: int = MAX_TEXT_CHARS, tail: bool = False) -> str:
    max_chars = max(100, int(max_chars))
    if len(text) <= max_chars:
        return text
    cut = len(text) - max_chars
    if tail:
        return f"...[truncated {cut} chars]...\n" + text[-max_chars:]
    return text[:max_chars] + f"\n...[truncated {cut} chars]..."


_HTML_COMMENT_RX = re.compile(r"<!--.*?-->", re.DOTALL)
_BLANK_LINES_RX = re.compile(r"\n{3,}")
_ANSI_RX = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def body_text(text: str | None, max_chars: int = MAX_TEXT_CHARS) -> str:
    """Markdown body for the model: drop hidden <!-- template comments -->, squeeze blank lines,
    then truncate."""
    text = _BLANK_LINES_RX.sub("\n\n", _HTML_COMMENT_RX.sub("", text or "")).strip()
    return truncate(text, max_chars) if text else ""


def org_path(c: GitHubClient, org: str, *, write: bool = False) -> str:
    """'/orgs/<org>'. Org-wide writes are refused while GITHUB_ALLOWED_REPOS is set, because
    they reach beyond the allowed repos."""
    if write and c.settings.allowed_repo_patterns:
        raise GitHubError("Organization-wide changes are disabled while GITHUB_ALLOWED_REPOS "
                          "is set (they affect repos outside the allow-list).")
    return f"/orgs/{c.owner(org)}"


def clamp(n: int, lo: int = 1, hi: int = 100) -> int:
    return max(lo, min(int(n), hi))


def pick(d: dict | None, *keys: str) -> dict:
    """Copy only `keys` from d (missing keys skipped)."""
    if not d:
        return {}
    return {k: d[k] for k in keys if k in d}


def decode_content(item: dict) -> str:
    if item.get("encoding") == "base64" and item.get("content") is not None:
        raw = base64.b64decode(item["content"])
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as e:
            raise GitHubError(f"{item.get('path')} is a binary file ({len(raw)} bytes).") from e
    return item.get("content") or ""


def labels(items: list | None) -> list[str]:
    return [lb["name"] if isinstance(lb, dict) else lb for lb in items or []]


# ---- compact output ---------------------------------------------------------------------------

_DROP_KEYS = {"node_id", "gravatar_id", "performed_via_github_app", "author_association",
              "_links", "permissions", "repository_url", "timeline_url", "sha_url"}
_ACTOR_TYPES = {"User", "Bot", "Organization", "Mannequin"}


def _is_api_url(v: str) -> bool:
    return v.startswith("https://api.") or "/api/v3/" in v


def _is_actor(v: dict) -> bool:
    return "login" in v and v.get("type") in _ACTOR_TYPES and "avatar_url" in v


def compact(value: Any) -> Any:
    """Shrink GitHub API data before it reaches the model (fewer tokens, same information):
    user/org objects -> login; drop API `*_url` links (keep `html_url`), node ids, nulls and
    empty values; reactions -> non-zero counts; license -> SPDX id."""
    if isinstance(value, dict):
        if _is_actor(value):
            return value["login"]
        out: dict[str, Any] = {}
        for k, v in value.items():
            if k in _DROP_KEYS or (k.endswith("_url") and k != "html_url"):
                continue
            if k == "url" and isinstance(v, str) and _is_api_url(v):
                continue  # API self-link; html_url is the useful one
            if k == "reactions" and isinstance(v, dict):
                v = {r: n for r, n in v.items() if isinstance(n, int) and n and r != "total_count"}
            elif k == "license" and isinstance(v, dict):
                v = v.get("spdx_id")
            else:
                v = compact(v)
            if v is None or v == "" or v == {}:
                continue
            out[k] = v
        return out
    if isinstance(value, list):
        items = (compact(v) for v in value)
        return [v for v in items if v is not None and v != {}]
    return value


def _compacting(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = await fn(*args, **kwargs)
        return compact(result) if isinstance(result, (dict, list)) else result

    return wrapper


def _audited(fn: Callable[..., Awaitable[Any]], audit: AuditLog) -> Callable[..., Awaitable[Any]]:
    """Record every call (arguments, outcome, duration) of a tool that changes GitHub."""
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        call_args = {k: v for k, v in kwargs.items() if not isinstance(v, Context)}
        start = time.monotonic()
        try:
            result = await fn(*args, **kwargs)
        except Exception as e:
            audit.record(fn.__name__, call_args, outcome="error", error=str(e),
                         duration_ms=round((time.monotonic() - start) * 1000))
            raise
        audit.record(fn.__name__, call_args, outcome="ok",
                     duration_ms=round((time.monotonic() - start) * 1000))
        return result

    return wrapper


# ---- concurrency ------------------------------------------------------------------------------

async def gather_limited(
    coros: Iterable[Awaitable[T]], limit: int = MAX_PARALLEL_REQUESTS,
    return_exceptions: bool = False,
) -> list[Any]:
    """asyncio.gather with at most `limit` requests in flight (results keep input order)."""
    sem = asyncio.Semaphore(limit)

    async def run(c: Awaitable[T]) -> T:
        async with sem:
            return await c

    return await asyncio.gather(*(run(c) for c in coros), return_exceptions=return_exceptions)


async def optional(coro: Awaitable[T], default: Any = None) -> Any:
    """Await `coro`; on a GitHubError (e.g. feature disabled, no permission) return a marker
    so one unavailable section doesn't fail a whole insight tool."""
    try:
        return await coro
    except GitHubError as e:
        return default if default is not None else {"unavailable": str(e)[:200]}


async def report(ctx: Context, done: float, total: float | None, msg: str) -> None:
    with contextlib.suppress(Exception):  # progress is best-effort
        await ctx.report_progress(done, total, msg)


# ---- logs -------------------------------------------------------------------------------------

_TS_RX = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ")
ERROR_RX = re.compile(
    r"##\[error\]|\berror\b|\bfailed\b|\bfailure\b|exception|traceback|fatal|panic:|"
    r"assert(ion)?error|exit code [1-9]|npm err!|✖|✗",
    re.IGNORECASE,
)


def strip_timestamps(text: str) -> list[str]:
    """Actions logs prefix each line with an ISO timestamp and may contain terminal color codes;
    drop both to save tokens."""
    return [_ANSI_RX.sub("", _TS_RX.sub("", line)) for line in text.splitlines()]


def error_excerpt(lines: list[str], context: int = 3, max_blocks: int = 8,
                  max_chars: int = 6000) -> list[dict]:
    """Blocks of lines around errors. `##[error]` lines win over heuristic matches."""
    hard = [i for i, ln in enumerate(lines) if "##[error]" in ln]
    hits = hard or [i for i, ln in enumerate(lines) if ERROR_RX.search(ln)]
    blocks: list[dict] = []
    last_hi = -1
    used = 0
    for i in (hits[-max_blocks * 3:] if not hard else hits):
        lo, hi = max(0, i - context, last_hi + 1), min(len(lines), i + context + 1)
        if lo >= hi:
            continue
        text = "\n".join(lines[lo:hi])
        if blocks and lo == last_hi + 1:
            blocks[-1]["text"] += "\n" + text
        else:
            blocks.append({"line": lo + 1, "text": text})
        last_hi = hi - 1
        used += len(text)
        if used > max_chars:
            break
    return blocks[-max_blocks:]


# ---- registration -----------------------------------------------------------------------------

class Registrar:
    """Registers tools with the right annotations and compact output; skips write tools in
    read-only mode; audits every write/destructive call."""

    def __init__(self, mcp: MCPServer, read_only: bool, audit: AuditLog | None = None) -> None:
        self._mcp = mcp
        self._read_only = read_only
        self._audit = audit

    def _add(self, fn: Callable[..., Any], annotations: ToolAnnotations,
             audited: bool = False) -> Callable[..., Any]:
        wrapped = _audited(fn, self._audit) if audited and self._audit else fn
        self._mcp.tool(annotations=annotations)(_compacting(wrapped))
        return fn

    def read(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        return self._add(fn, _READ)

    def write(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        return fn if self._read_only else self._add(fn, _WRITE, audited=True)

    def destructive(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        return fn if self._read_only else self._add(fn, _DESTRUCTIVE, audited=True)
