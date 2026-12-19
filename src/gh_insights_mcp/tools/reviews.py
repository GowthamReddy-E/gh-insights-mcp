"""Code review: reviews, inline comments, review threads (resolve/unresolve), submit a review with
inline comments and suggestions, reply, dismiss."""

from __future__ import annotations

from typing import Literal

from mcp.server.mcpserver import Context
from pydantic import BaseModel, Field

from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import Registrar, body_text, clamp, gh, pick, truncate


class InlineComment(BaseModel):
    path: str = Field(description="File path in the PR")
    line: int = Field(description="Line number in the file (new version, or old with side=LEFT)")
    body: str = Field(description="Comment text. A ```suggestion block proposes a code change.")
    side: Literal["RIGHT", "LEFT"] = "RIGHT"
    start_line: int | None = Field(None, description="First line, for multi-line comments")


_THREADS_Q = """query($owner:String!,$name:String!,$n:Int!,$after:String){
  repository(owner:$owner,name:$name){pullRequest(number:$n){
    reviewThreads(first:100,after:$after){pageInfo{hasNextPage endCursor}
      nodes{id isResolved isOutdated path line startLine
        comments(first:20){totalCount nodes{databaseId author{login} body createdAt}}}}}}}"""


async def review_threads(ctx: Context, repo: str, number: int) -> list[dict]:
    c = gh(ctx)
    owner, name = c.repo(repo).removeprefix("/repos/").split("/")
    threads: list[dict] = []
    after = None
    for _ in range(5):  # up to 500 threads
        data = await c.graphql(_THREADS_Q, {"owner": owner, "name": name, "n": int(number),
                                            "after": after})
        rt = (((data.get("repository") or {}).get("pullRequest") or {}).get("reviewThreads")
              or {})
        threads.extend(rt.get("nodes") or [])
        if not (rt.get("pageInfo") or {}).get("hasNextPage"):
            break
        after = rt["pageInfo"]["endCursor"]
    return threads


def register(t: Registrar) -> None:
    @t.read
    async def list_reviews(ctx: Context, repo: str, number: int) -> dict:
        """Submitted reviews on a PR and the latest decision per reviewer (APPROVED,
        CHANGES_REQUESTED, COMMENTED, DISMISSED)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/pulls/{int(number)}/reviews", limit=300)
        latest: dict[str, str] = {}
        for r in items:
            who = S.login(r.get("user")) or "?"
            if r.get("state") != "COMMENTED" or who not in latest:
                latest[who] = r.get("state")
        return {"latest_by_reviewer": latest, "reviews": [
            {"id": r.get("id"), "reviewer": S.login(r.get("user")), "state": r.get("state"),
             "submitted_at": r.get("submitted_at"), "body": body_text(r.get("body") or "", 1500),
             "commit": (r.get("commit_id") or "")[:12]} for r in items]}

    @t.read
    async def list_review_threads(ctx: Context, repo: str, number: int,
                                  unresolved_only: bool = True) -> dict:
        """Inline review conversations on a PR, grouped by thread with resolved/outdated state.
        Use the thread `id` with resolve_review_thread and a comment id with
        reply_to_review_comment."""
        threads = await review_threads(ctx, repo, number)
        out = []
        for th in threads:
            if unresolved_only and th.get("isResolved"):
                continue
            comments = (th.get("comments") or {}).get("nodes") or []
            out.append({
                "id": th["id"], "path": th.get("path"), "line": th.get("line"),
                "resolved": th.get("isResolved"), "outdated": th.get("isOutdated"),
                "comments": [{"id": cm.get("databaseId"),
                              "author": (cm.get("author") or {}).get("login"),
                              "body": body_text(cm.get("body") or "", 1500)} for cm in comments],
            })
        return {"total": len(threads),
                "unresolved": sum(1 for th in threads if not th.get("isResolved")),
                "threads": out}

    @t.read
    async def list_review_comments(ctx: Context, repo: str, number: int, limit: int = 100
                                   ) -> list[dict]:
        """All inline (diff) comments on a PR, flat, oldest first."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/pulls/{int(number)}/comments",
                                    limit=clamp(limit, 1, 500))
        return [{**S.comment(x), **pick(x, "path", "line", "in_reply_to_id"),
                 "diff_hunk": truncate(x.get("diff_hunk") or "", 400, tail=True)} for x in items]

    @t.write
    async def create_review(
        ctx: Context, repo: str, number: int,
        event: Literal["APPROVE", "REQUEST_CHANGES", "COMMENT"] = "COMMENT", body: str = "",
        comments: list[InlineComment] | None = None, commit_id: str = "",
    ) -> dict:
        """Submit a PR review: approve, request changes, or comment, optionally with inline
        comments on specific lines. In a comment body, a ```suggestion fenced block proposes
        replacement code the author can apply with one click."""
        c = gh(ctx)
        data: dict = {"event": event}
        if body:
            data["body"] = body
        if commit_id:
            data["commit_id"] = commit_id
        if comments:
            data["comments"] = [
                {k: v for k, v in cm.model_dump().items() if v is not None} for cm in comments]
        r = await c.post(f"{c.repo(repo)}/pulls/{int(number)}/reviews", data)
        return {"id": r.get("id"), "state": r.get("state"), "html_url": r.get("html_url")}

    @t.write
    async def add_review_comment(ctx: Context, repo: str, number: int, path: str, line: int,
                                 body: str, side: Literal["RIGHT", "LEFT"] = "RIGHT",
                                 start_line: int = 0, commit_id: str = "") -> dict:
        """Add a single inline comment on a PR line without submitting a full review."""
        c = gh(ctx)
        base = c.repo(repo)
        if not commit_id:
            commit_id = (await c.get_json(f"{base}/pulls/{int(number)}"))["head"]["sha"]
        data: dict = {"body": body, "path": path, "line": line, "side": side,
                      "commit_id": commit_id}
        if start_line:
            data["start_line"] = start_line
        return S.comment(await c.post(f"{base}/pulls/{int(number)}/comments", data))

    @t.write
    async def reply_to_review_comment(ctx: Context, repo: str, number: int, comment_id: int,
                                      body: str) -> dict:
        """Reply in an inline review thread (comment_id = any comment of that thread)."""
        c = gh(ctx)
        return S.comment(await c.post(
            f"{c.repo(repo)}/pulls/{int(number)}/comments/{int(comment_id)}/replies",
            {"body": body}))

    @t.write
    async def resolve_review_thread(ctx: Context, thread_id: str, resolve: bool = True) -> str:
        """Resolve (or unresolve) a review thread by its id from list_review_threads."""
        name = "resolveReviewThread" if resolve else "unresolveReviewThread"
        m = f"mutation($id:ID!){{{name}(input:{{threadId:$id}}){{thread{{isResolved}}}}}}"
        await gh(ctx).graphql(m, {"id": thread_id}, mutation=True)
        return f"Thread {'resolved' if resolve else 'unresolved'}"

    @t.destructive
    async def dismiss_review(ctx: Context, repo: str, number: int, review_id: int,
                             message: str) -> dict:
        """Dismiss a submitted review (e.g. a stale 'changes requested'). Needs write access."""
        c = gh(ctx)
        r = await c.put(f"{c.repo(repo)}/pulls/{int(number)}/reviews/{int(review_id)}/dismissals",
                        {"message": message, "event": "DISMISS"})
        return {"id": r.get("id"), "state": r.get("state")}
