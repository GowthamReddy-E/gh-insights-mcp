"""Issues: list/search/read (with comments + timeline), create/update/close, comments, labels,
milestones, assignees, sub-issues, reactions, locking."""

from __future__ import annotations

from typing import Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError, q
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import (
    Registrar,
    body_text,
    clamp,
    gather_limited,
    gh,
    pick,
)


async def _empty() -> tuple[list, bool]:
    return [], False


Reaction = Literal["+1", "-1", "laugh", "confused", "heart", "hooray", "rocket", "eyes"]


def register(t: Registrar) -> None:
    @t.read
    async def list_issues(
        ctx: Context, repo: str, state: Literal["open", "closed", "all"] = "open",
        labels: str = "", assignee: str = "", creator: str = "", mentioned: str = "",
        milestone: str = "", since: str = "",
        sort: Literal["created", "updated", "comments"] = "updated", limit: int = 30,
    ) -> dict:
        """Issues of a repo (pull requests excluded). `labels` is comma-separated; `assignee`
        may be a login, 'none' or '*'; `milestone` a number, 'none' or '*'; `since` ISO 8601."""
        c = gh(ctx)
        params = {"state": state, "labels": labels or None, "assignee": assignee or None,
                  "creator": creator or None, "mentioned": mentioned or None,
                  "milestone": milestone or None, "since": since or None, "sort": sort}
        items, more = await c.paginate(f"{c.repo(repo)}/issues", limit=clamp(limit, 1, 300),
                                       **params)
        issues = [S.issue(i) for i in items if "pull_request" not in i]
        return {"count": len(issues), "truncated": more, "issues": issues}

    @t.read
    async def search_issues(ctx: Context, query: str,
                            sort: Literal["best-match", "created", "updated", "comments",
                                          "reactions"] = "best-match",
                            limit: int = 30) -> dict:
        """Search issues AND pull requests with GitHub search syntax, across repos. Examples:
        'repo:o/r is:issue is:open label:bug', 'org:my-org is:pr review-requested:@me',
        'is:issue assignee:@me is:open', 'is:pr is:merged merged:>2026-01-01 author:jane'."""
        params = {"q": query, "per_page": clamp(limit)}
        if sort != "best-match":
            params["sort"] = sort
        data = await gh(ctx).get_json("/search/issues", **params)
        items = []
        for i in data.get("items", []):
            row = S.issue(i)
            row["repo"] = "/".join((i.get("html_url") or "").split("/")[3:5])
            items.append(row)
        return {"total_count": data.get("total_count"),
                "incomplete": data.get("incomplete_results"), "items": items}

    @t.read
    async def get_issue(ctx: Context, repo: str, number: int, comments_limit: int = 30,
                        max_body_chars: int = 8000) -> dict:
        """An issue with its body, its first `comments_limit` comments, and cross-references
        (linked PRs and issues that mention it) from the timeline."""
        c = gh(ctx)
        base = f"{c.repo(repo)}/issues/{int(number)}"
        n = clamp(comments_limit, 0, 100)
        issue, comments, timeline = await gather_limited([
            c.get_json(base),
            c.paginate(f"{base}/comments", limit=n) if n else _empty(),
            c.paginate(f"{base}/timeline", limit=100),
        ])
        out = S.issue(issue)
        out["body"] = body_text(issue.get("body") or "", max_body_chars)
        out["reactions"] = issue.get("reactions")
        out["locked"] = issue.get("locked")
        out["comments"] = [S.comment(x) for x in comments[0]]
        if issue.get("comments", 0) > len(out["comments"]):
            out["more_comments"] = "use list_issue_comments for the rest"
        refs = []
        for ev in timeline[0]:
            if ev.get("event") == "cross-referenced":
                src = (ev.get("source") or {}).get("issue") or {}
                refs.append({"number": src.get("number"), "title": src.get("title"),
                             "state": src.get("state"), "is_pr": "pull_request" in src,
                             "repo": "/".join((src.get("html_url") or "").split("/")[3:5])})
            elif ev.get("event") in ("connected", "closed") and ev.get("commit_id"):
                refs.append({"closed_by_commit": ev["commit_id"][:12]})
        out["linked"] = refs
        return out

    @t.read
    async def list_issue_comments(ctx: Context, repo: str, number: int, since: str = "",
                                  limit: int = 50) -> list[dict]:
        """Comments on an issue or pull request (conversation tab), oldest first."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/issues/{int(number)}/comments",
                                    limit=clamp(limit, 1, 300), since=since or None)
        return [S.comment(x) for x in items]

    @t.read
    async def list_labels(ctx: Context, repo: str, limit: int = 100) -> list[dict]:
        """Labels defined in a repo."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/labels", limit=clamp(limit, 1, 300))
        return [pick(x, "name", "color", "description") for x in items]

    @t.read
    async def list_milestones(ctx: Context, repo: str,
                              state: Literal["open", "closed", "all"] = "open") -> list[dict]:
        """Milestones with progress (open/closed issue counts) and due dates."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/milestones", limit=100, state=state,
                                    sort="due_on")
        return [pick(m, "number", "title", "state", "open_issues", "closed_issues", "due_on",
                     "description", "html_url") for m in items]

    @t.read
    async def list_sub_issues(ctx: Context, repo: str, number: int) -> list[dict]:
        """Sub-issues (child tasks) of an issue."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/issues/{int(number)}/sub_issues", limit=100)
        return [S.issue(i) for i in items]

    @t.write
    async def create_issue(ctx: Context, repo: str, title: str, body: str = "",
                           labels: list[str] | None = None, assignees: list[str] | None = None,
                           milestone: int | None = None, type: str = "") -> dict:
        """Open a new issue. `type` sets the org issue type (e.g. 'Bug') where enabled."""
        c = gh(ctx)
        data: dict = {"title": title, "body": body}
        if labels:
            data["labels"] = labels
        if assignees:
            data["assignees"] = assignees
        if milestone:
            data["milestone"] = milestone
        if type:
            data["type"] = type
        return S.issue(await c.post(f"{c.repo(repo)}/issues", data))

    @t.write
    async def update_issue(
        ctx: Context, repo: str, number: int, title: str | None = None, body: str | None = None,
        state: Literal["open", "closed"] | None = None,
        state_reason: Literal["completed", "not_planned", "duplicate", "reopened"] | None = None,
        labels: list[str] | None = None, assignees: list[str] | None = None,
        milestone: int | None = None,
    ) -> dict:
        """Edit or close/reopen an issue (also works for PR title/body/labels/assignees). Only
        passed fields change; `labels`/`assignees` REPLACE the current lists (use add_labels to
        append). milestone=0 removes the milestone."""
        c = gh(ctx)
        data = {k: v for k, v in {"title": title, "body": body, "state": state,
                                  "state_reason": state_reason, "labels": labels,
                                  "assignees": assignees}.items() if v is not None}
        if milestone is not None:
            data["milestone"] = milestone or None
        if not data:
            raise GitHubError("Nothing to update: pass at least one field.")
        return S.issue(await c.patch(f"{c.repo(repo)}/issues/{int(number)}", data))

    @t.write
    async def add_issue_comment(ctx: Context, repo: str, number: int, body: str) -> dict:
        """Comment on an issue or pull request (conversation tab). For inline code comments on a
        PR use create_review."""
        c = gh(ctx)
        return S.comment(await c.post(f"{c.repo(repo)}/issues/{int(number)}/comments",
                                      {"body": body}))

    @t.write
    async def update_issue_comment(ctx: Context, repo: str, comment_id: int, body: str) -> dict:
        """Edit an issue/PR conversation comment."""
        c = gh(ctx)
        return S.comment(await c.patch(f"{c.repo(repo)}/issues/comments/{int(comment_id)}",
                                       {"body": body}))

    @t.destructive
    async def delete_issue_comment(ctx: Context, repo: str, comment_id: int) -> str:
        """Delete an issue/PR conversation comment."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/issues/comments/{int(comment_id)}")
        return f"Deleted comment {comment_id}"

    @t.write
    async def add_labels(ctx: Context, repo: str, number: int, labels: list[str]) -> list[str]:
        """Add labels to an issue/PR (keeps existing ones). Returns the resulting labels."""
        c = gh(ctx)
        res = await c.post(f"{c.repo(repo)}/issues/{int(number)}/labels", {"labels": labels})
        return [x["name"] for x in res]

    @t.write
    async def remove_label(ctx: Context, repo: str, number: int, label: str) -> list[str]:
        """Remove one label from an issue/PR. Returns the remaining labels."""
        c = gh(ctx)
        res = await c.delete(f"{c.repo(repo)}/issues/{int(number)}/labels/{q(label)}")
        return [x["name"] for x in res or []]

    @t.write
    async def add_assignees(ctx: Context, repo: str, number: int, assignees: list[str],
                            remove: bool = False) -> dict:
        """Add (or with remove=true, remove) assignees on an issue/PR."""
        c = gh(ctx)
        path = f"{c.repo(repo)}/issues/{int(number)}/assignees"
        res = await (c.delete(path, {"assignees": assignees}) if remove
                     else c.post(path, {"assignees": assignees}))
        return {"assignees": [S.login(a) for a in res.get("assignees") or []]}

    @t.write
    async def create_label(ctx: Context, repo: str, name: str, color: str = "ededed",
                           description: str = "") -> dict:
        """Create a label. `color` is a hex code without '#'."""
        c = gh(ctx)
        return pick(await c.post(f"{c.repo(repo)}/labels",
                                 {"name": name, "color": color.lstrip("#"),
                                  "description": description}), "name", "color", "description")

    @t.write
    async def update_label(ctx: Context, repo: str, name: str, new_name: str = "",
                           color: str = "", description: str | None = None) -> dict:
        """Rename or recolor a label, or change its description."""
        c = gh(ctx)
        data: dict = {}
        if new_name:
            data["new_name"] = new_name
        if color:
            data["color"] = color.lstrip("#")
        if description is not None:
            data["description"] = description
        return pick(await c.patch(f"{c.repo(repo)}/labels/{q(name)}", data),
                    "name", "color", "description")

    @t.destructive
    async def delete_label(ctx: Context, repo: str, name: str) -> str:
        """Delete a label from the repo (removes it from every issue/PR)."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/labels/{q(name)}")
        return f"Deleted label {name}"

    @t.write
    async def create_milestone(ctx: Context, repo: str, title: str, description: str = "",
                               due_on: str = "") -> dict:
        """Create a milestone. `due_on` is ISO 8601, e.g. '2026-12-31T00:00:00Z'."""
        c = gh(ctx)
        data = {"title": title, "description": description}
        if due_on:
            data["due_on"] = due_on
        return pick(await c.post(f"{c.repo(repo)}/milestones", data),
                    "number", "title", "state", "due_on", "html_url")

    @t.write
    async def update_milestone(ctx: Context, repo: str, number: int, title: str | None = None,
                               state: Literal["open", "closed"] | None = None,
                               description: str | None = None, due_on: str | None = None) -> dict:
        """Edit or close a milestone."""
        c = gh(ctx)
        data = {k: v for k, v in {"title": title, "state": state, "description": description,
                                  "due_on": due_on}.items() if v is not None}
        return pick(await c.patch(f"{c.repo(repo)}/milestones/{int(number)}", data),
                    "number", "title", "state", "due_on", "open_issues", "closed_issues")

    @t.write
    async def add_sub_issue(ctx: Context, repo: str, number: int, sub_issue_number: int) -> dict:
        """Make issue `sub_issue_number` (same repo) a sub-issue of `number`."""
        c = gh(ctx)
        base = c.repo(repo)
        child = await c.get_json(f"{base}/issues/{int(sub_issue_number)}")
        res = await c.post(f"{base}/issues/{int(number)}/sub_issues",
                           {"sub_issue_id": child["id"]})
        return {"parent": number, "sub_issue": sub_issue_number,
                "sub_issues_summary": res.get("sub_issues_summary")}

    @t.write
    async def lock_issue(ctx: Context, repo: str, number: int, lock: bool = True,
                         reason: Literal["off-topic", "too heated", "resolved", "spam", ""] = ""
                         ) -> str:
        """Lock (or unlock) the conversation on an issue/PR."""
        c = gh(ctx)
        path = f"{c.repo(repo)}/issues/{int(number)}/lock"
        if lock:
            await c.put(path, {"lock_reason": reason} if reason else {})
        else:
            await c.delete(path)
        return f"{'Locked' if lock else 'Unlocked'} #{number}"

    @t.write
    async def add_reaction(ctx: Context, repo: str, content: Reaction,
                           issue_number: int = 0, comment_id: int = 0,
                           review_comment_id: int = 0) -> str:
        """React with an emoji to an issue/PR (`issue_number`), a conversation comment
        (`comment_id`) or an inline review comment (`review_comment_id`)."""
        c = gh(ctx)
        base = c.repo(repo)
        if issue_number:
            path = f"{base}/issues/{int(issue_number)}/reactions"
        elif comment_id:
            path = f"{base}/issues/comments/{int(comment_id)}/reactions"
        elif review_comment_id:
            path = f"{base}/pulls/comments/{int(review_comment_id)}/reactions"
        else:
            raise GitHubError("Pass issue_number, comment_id or review_comment_id.")
        await c.post(path, {"content": content})
        return f"Reacted {content}"
