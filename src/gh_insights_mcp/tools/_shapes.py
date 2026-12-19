"""Small per-entity projections used by list tools, so lists stay cheap for the model.
Detail tools (get_*) return fuller data, which `compact()` trims generically."""

from __future__ import annotations

from typing import Any

from gh_insights_mcp.tools._common import body_text, labels, pick


def login(u: Any) -> str | None:
    return u.get("login") if isinstance(u, dict) else u


def repo(r: dict) -> dict:
    out = pick(r, "full_name", "description", "private", "fork", "archived", "default_branch",
               "language", "stargazers_count", "forks_count", "open_issues_count", "topics",
               "pushed_at", "html_url", "visibility")
    return out


def issue(i: dict) -> dict:
    out = pick(i, "number", "title", "state", "state_reason", "comments", "created_at",
               "updated_at", "closed_at", "html_url")
    out["author"] = login(i.get("user"))
    out["labels"] = labels(i.get("labels"))
    out["assignees"] = [login(a) for a in i.get("assignees") or []]
    if i.get("milestone"):
        out["milestone"] = i["milestone"].get("title")
    if "pull_request" in i:
        out["is_pull_request"] = True
    return out


def pull(p: dict) -> dict:
    out = pick(p, "number", "title", "state", "draft", "created_at", "updated_at", "merged_at",
               "html_url")
    out["author"] = login(p.get("user"))
    out["base"] = (p.get("base") or {}).get("ref")
    out["head"] = (p.get("head") or {}).get("label") or (p.get("head") or {}).get("ref")
    out["labels"] = labels(p.get("labels"))
    if p.get("requested_reviewers"):
        out["requested_reviewers"] = [login(r) for r in p["requested_reviewers"]]
    return out


def commit(c: dict) -> dict:
    info = c.get("commit") or {}
    msg = info.get("message") or ""
    return {
        "sha": (c.get("sha") or "")[:12],
        "message": msg.splitlines()[0][:200] if msg else "",
        "author": login(c.get("author")) or (info.get("author") or {}).get("name"),
        "date": (info.get("author") or {}).get("date"),
    }


def run(r: dict) -> dict:
    out = pick(r, "id", "name", "display_title", "event", "status", "conclusion", "head_branch",
               "run_number", "run_attempt", "created_at", "updated_at", "html_url")
    out["head_sha"] = (r.get("head_sha") or "")[:12]
    out["actor"] = login(r.get("actor"))
    return out


def run_prs(r: dict) -> list[int]:
    """PR numbers of a workflow run, only those in the run's own repository. (For some events
    GitHub also lists PRs of forks whose head matches the branch; those numbers are meaningless
    here.)"""
    own = ((r.get("repository") or {}).get("url") or "").lower()
    return [p["number"] for p in r.get("pull_requests") or []
            if not own or ((p.get("base") or {}).get("repo") or {}).get("url", "").lower() == own]


def job(j: dict) -> dict:
    out = pick(j, "id", "name", "status", "conclusion", "started_at", "completed_at", "html_url",
               "runner_name")
    failed = [s["name"] for s in j.get("steps") or [] if s.get("conclusion") == "failure"]
    if failed:
        out["failed_steps"] = failed
    return out


def release(r: dict) -> dict:
    out = pick(r, "id", "tag_name", "name", "draft", "prerelease", "created_at", "published_at",
               "html_url")
    out["author"] = login(r.get("author"))
    if r.get("assets"):
        out["assets"] = [pick(a, "name", "size", "download_count") for a in r["assets"]]
    return out


def comment(c: dict, max_chars: int = 2000) -> dict:
    out = pick(c, "id", "created_at", "updated_at", "html_url")
    out["author"] = login(c.get("user"))
    out["body"] = body_text(c.get("body") or "", max_chars)
    return out


def check_run(c: dict) -> dict:
    out = pick(c, "id", "name", "status", "conclusion", "started_at", "completed_at",
               "html_url")
    out["app"] = (c.get("app") or {}).get("slug")
    title = (c.get("output") or {}).get("title")
    if title:
        out["title"] = title
    return out
