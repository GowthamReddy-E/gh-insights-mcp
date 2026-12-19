"""Pull requests: list/read, diff, files, commits, checks, create/update, draft state, reviewers,
update branch, auto-merge, merge."""

from __future__ import annotations

import fnmatch
from typing import Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError, qpath
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import (
    MAX_TEXT_CHARS,
    Registrar,
    body_text,
    clamp,
    gh,
    pick,
    truncate,
)
from gh_insights_mcp.tools.code import commit_checks


def _split(diff: str) -> list[tuple[str, str]]:
    """Unified diff -> [(path, text)] per file."""
    out: list[tuple[str, str]] = []
    cur: list[str] = []
    path = ""
    for line in diff.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if cur:
                out.append((path, "".join(cur)))
            cur = []
            path = line.split(" b/", 1)[-1].strip()
        cur.append(line)
    if cur:
        out.append((path, "".join(cur)))
    return out


async def _node_id(ctx: Context, repo: str, number: int) -> str:
    c = gh(ctx)
    return (await c.get_json(f"{c.repo(repo)}/pulls/{int(number)}"))["node_id"]


def register(t: Registrar) -> None:
    @t.read
    async def list_pulls(
        ctx: Context, repo: str, state: Literal["open", "closed", "all"] = "open",
        base: str = "", head: str = "",
        sort: Literal["created", "updated", "popularity", "long-running"] = "updated",
        limit: int = 30,
    ) -> dict:
        """Pull requests of a repo. `base` filters by target branch; `head` by source as
        'user:branch'. For cross-repo or richer filters (author, review state, label) use
        search_issues with 'is:pr'."""
        c = gh(ctx)
        items, more = await c.paginate(
            f"{c.repo(repo)}/pulls", limit=clamp(limit, 1, 300), state=state,
            base=base or None, head=head or None, sort=sort, direction="desc")
        return {"count": len(items), "truncated": more, "pulls": [S.pull(p) for p in items]}

    @t.read
    async def get_pull(ctx: Context, repo: str, number: int, max_body_chars: int = 8000) -> dict:
        """A pull request: body, branches, head sha, mergeability, size, review requests and
        merge info. For everything at once (CI, reviews, threads) use analyze_pr."""
        c = gh(ctx)
        p = await c.get_json(f"{c.repo(repo)}/pulls/{int(number)}")
        out = S.pull(p)
        out.update(pick(p, "mergeable", "mergeable_state", "rebaseable", "merged", "commits",
                        "additions", "deletions", "changed_files", "comments", "review_comments",
                        "maintainer_can_modify", "closed_at"))
        out["head_sha"] = (p.get("head") or {}).get("sha")
        out["head_repo"] = ((p.get("head") or {}).get("repo") or {}).get("full_name")
        out["merged_by"] = S.login(p.get("merged_by"))
        out["requested_teams"] = [x.get("slug") for x in p.get("requested_teams") or []]
        out["assignees"] = [S.login(a) for a in p.get("assignees") or []]
        if p.get("milestone"):
            out["milestone"] = p["milestone"].get("title")
        if p.get("auto_merge"):
            out["auto_merge"] = p["auto_merge"].get("merge_method")
        out["body"] = body_text(p.get("body") or "", max_body_chars)
        return out

    @t.read
    async def get_pull_diff(ctx: Context, repo: str, number: int, paths: str = "",
                            max_chars: int = MAX_TEXT_CHARS, max_chars_per_file: int = 6000
                            ) -> dict:
        """Unified diff of a PR. Filter with `paths` (comma-separated globs, e.g.
        'src/*.py,*.md'). Each file's diff is capped at `max_chars_per_file`, the total at
        `max_chars`; skipped files are listed so you can fetch them with a narrower filter."""
        c = gh(ctx)
        diff = await c.get_text(f"{c.repo(repo)}/pulls/{int(number)}",
                                accept="application/vnd.github.diff")
        globs = [g.strip() for g in paths.split(",") if g.strip()]
        parts = [(p, d) for p, d in _split(diff)
                 if not globs or any(fnmatch.fnmatch(p, g) for g in globs)]
        out, skipped, used = [], [], 0
        for p, d in parts:
            d = truncate(d, max_chars_per_file)
            if used + len(d) > max_chars:
                skipped.append(p)
                continue
            out.append(d)
            used += len(d)
        return {"files": len(parts), "diff": "".join(out), "skipped_files": skipped}

    @t.read
    async def list_pull_files(ctx: Context, repo: str, number: int, limit: int = 300) -> dict:
        """Files changed in a PR with status and +/- line counts (no diff)."""
        c = gh(ctx)
        items, more = await c.paginate(f"{c.repo(repo)}/pulls/{int(number)}/files",
                                       limit=clamp(limit, 1, 3000))
        return {"count": len(items), "truncated": more, "files": [
            pick(f, "filename", "status", "additions", "deletions", "previous_filename")
            for f in items]}

    @t.read
    async def list_pull_commits(ctx: Context, repo: str, number: int, limit: int = 100
                                ) -> list[dict]:
        """Commits in a PR, oldest first."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/pulls/{int(number)}/commits",
                                    limit=clamp(limit, 1, 250))
        return [S.commit(x) for x in items]

    @t.read
    async def get_pull_checks(ctx: Context, repo: str, number: int) -> dict:
        """CI state of a PR's head commit: overall state, failing/pending checks and all check
        runs. For the failure reason use analyze_pr or analyze_workflow_failure."""
        c = gh(ctx)
        p = await c.get_json(f"{c.repo(repo)}/pulls/{int(number)}")
        return {"head_sha": p["head"]["sha"], **await commit_checks(ctx, repo, p["head"]["sha"])}

    @t.write
    async def create_pull(ctx: Context, repo: str, title: str, head: str, base: str = "",
                          body: str = "", draft: bool = False,
                          maintainer_can_modify: bool = True) -> dict:
        """Open a pull request from `head` (branch, or 'user:branch' for a fork) into `base`
        (default branch when empty)."""
        c = gh(ctx)
        path = c.repo(repo)
        if not base:
            base = (await c.get_json(path))["default_branch"]
        p = await c.post(f"{path}/pulls", {"title": title, "head": head, "base": base,
                                           "body": body, "draft": draft,
                                           "maintainer_can_modify": maintainer_can_modify})
        return S.pull(p)

    @t.write
    async def update_pull(ctx: Context, repo: str, number: int, title: str | None = None,
                          body: str | None = None, base: str | None = None,
                          state: Literal["open", "closed"] | None = None) -> dict:
        """Edit a PR's title/body/base branch, or close/reopen it. Labels and assignees: use
        add_labels / update_issue. Draft state: set_pull_draft."""
        c = gh(ctx)
        data = {k: v for k, v in {"title": title, "body": body, "base": base,
                                  "state": state}.items() if v is not None}
        if not data:
            raise GitHubError("Nothing to update: pass at least one field.")
        return S.pull(await c.patch(f"{c.repo(repo)}/pulls/{int(number)}", data))

    @t.write
    async def set_pull_draft(ctx: Context, repo: str, number: int, draft: bool) -> str:
        """Mark a PR ready for review (draft=false) or convert it back to a draft."""
        c = gh(ctx)
        node = await _node_id(ctx, repo, number)
        if draft:
            m = "mutation($id:ID!){convertPullRequestToDraft(input:{pullRequestId:$id}){" \
                "pullRequest{isDraft}}}"
        else:
            m = "mutation($id:ID!){markPullRequestReadyForReview(input:{pullRequestId:$id}){" \
                "pullRequest{isDraft}}}"
        await c.graphql(m, {"id": node}, mutation=True)
        return f"#{number} is now {'a draft' if draft else 'ready for review'}"

    @t.write
    async def request_reviewers(ctx: Context, repo: str, number: int,
                                reviewers: list[str] | None = None,
                                team_reviewers: list[str] | None = None,
                                remove: bool = False) -> dict:
        """Request (or with remove=true, un-request) reviews from users and/or teams (team
        slugs)."""
        c = gh(ctx)
        path = f"{c.repo(repo)}/pulls/{int(number)}/requested_reviewers"
        body = {"reviewers": reviewers or [], "team_reviewers": team_reviewers or []}
        if remove:
            await c.delete(path, body)
            return {"removed": body}
        p = await c.post(path, body)
        return {"requested_reviewers": [S.login(r) for r in p.get("requested_reviewers") or []],
                "requested_teams": [x.get("slug") for x in p.get("requested_teams") or []]}

    @t.write
    async def update_pull_branch(ctx: Context, repo: str, number: int) -> str:
        """Merge the latest base branch into the PR branch ('Update branch' button)."""
        c = gh(ctx)
        r = await c.put(f"{c.repo(repo)}/pulls/{int(number)}/update-branch")
        return r.get("message", "Branch update scheduled")

    @t.write
    async def set_auto_merge(ctx: Context, repo: str, number: int, enable: bool = True,
                             merge_method: Literal["MERGE", "SQUASH", "REBASE"] = "SQUASH"
                             ) -> str:
        """Enable auto-merge (merges once required checks and reviews pass) or disable it. The
        repo must allow auto-merge."""
        c = gh(ctx)
        node = await _node_id(ctx, repo, number)
        if enable:
            m = ("mutation($id:ID!,$m:PullRequestMergeMethod!){enablePullRequestAutoMerge("
                 "input:{pullRequestId:$id,mergeMethod:$m}){clientMutationId}}")
            await c.graphql(m, {"id": node, "m": merge_method}, mutation=True)
            return f"Auto-merge ({merge_method.lower()}) enabled for #{number}"
        m = ("mutation($id:ID!){disablePullRequestAutoMerge(input:{pullRequestId:$id})"
             "{clientMutationId}}")
        await c.graphql(m, {"id": node}, mutation=True)
        return f"Auto-merge disabled for #{number}"

    @t.destructive
    async def merge_pull(ctx: Context, repo: str, number: int,
                         merge_method: Literal["merge", "squash", "rebase"] = "squash",
                         commit_title: str = "", commit_message: str = "",
                         expected_head_sha: str = "", delete_branch: bool = False) -> dict:
        """Merge a pull request. Pass `expected_head_sha` to refuse if new commits were pushed
        since you reviewed it. `delete_branch` removes the head branch afterwards (same-repo
        PRs only)."""
        c = gh(ctx)
        base = c.repo(repo)
        body: dict = {"merge_method": merge_method}
        if commit_title:
            body["commit_title"] = commit_title
        if commit_message:
            body["commit_message"] = commit_message
        if expected_head_sha:
            body["sha"] = expected_head_sha
        r = await c.put(f"{base}/pulls/{int(number)}/merge", body)
        out = {"merged": r.get("merged"), "sha": r.get("sha"), "message": r.get("message")}
        if delete_branch and r.get("merged"):
            p = await c.get_json(f"{base}/pulls/{int(number)}", cache=False)
            head = p.get("head") or {}
            if (head.get("repo") or {}).get("full_name") == (p.get("base") or {}).get(
                    "repo", {}).get("full_name"):
                await c.delete(f"{base}/git/refs/heads/{qpath(head['ref'])}")
                out["deleted_branch"] = head["ref"]
        return out
