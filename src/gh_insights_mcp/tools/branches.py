"""Branches and tags: list, inspect (incl. protection), create, rename, delete."""

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError, q, qpath
from gh_insights_mcp.tools._common import Registrar, clamp, gh, optional, pick


async def resolve_sha(ctx: Context, repo: str, ref: str) -> str:
    """Branch, tag or sha -> commit sha."""
    c = gh(ctx)
    text = await c.get_text(f"{c.repo(repo)}/commits/{qpath(ref)}",
                            accept="application/vnd.github.sha")
    return text.strip()


def register(t: Registrar) -> None:
    @t.read
    async def list_branches(ctx: Context, repo: str, protected_only: bool = False,
                            limit: int = 100) -> dict:
        """List branches with their head commit and whether they are protected."""
        c = gh(ctx)
        params = {"protected": "true"} if protected_only else {}
        items, more = await c.paginate(f"{c.repo(repo)}/branches", limit=clamp(limit, 1, 500),
                                       **params)
        return {"count": len(items), "truncated": more, "branches": [
            {"name": b["name"], "sha": b["commit"]["sha"][:12], "protected": b.get("protected")}
            for b in items]}

    @t.read
    async def get_branch(ctx: Context, repo: str, branch: str) -> dict:
        """Branch head commit plus a summary of its protection rules (required reviews and
        status checks, admin enforcement, linear history, ...)."""
        c = gh(ctx)
        base = c.repo(repo)
        b = await c.get_json(f"{base}/branches/{q(branch)}")
        head = b.get("commit") or {}
        out = {"name": b.get("name"), "protected": b.get("protected"),
               "sha": head.get("sha"),
               "message": ((head.get("commit") or {}).get("message") or "").splitlines()[:1],
               "date": ((head.get("commit") or {}).get("author") or {}).get("date")}
        if b.get("protected"):
            p = await optional(c.get_json(f"{base}/branches/{q(branch)}/protection"))
            if "unavailable" in p:
                out["protection"] = p
            else:
                rv = p.get("required_pull_request_reviews") or {}
                sc = p.get("required_status_checks") or {}
                out["protection"] = {
                    "required_approvals": rv.get("required_approving_review_count"),
                    "dismiss_stale_reviews": rv.get("dismiss_stale_reviews"),
                    "require_code_owner_reviews": rv.get("require_code_owner_reviews"),
                    "required_checks": sc.get("contexts"),
                    "strict_up_to_date": sc.get("strict"),
                    "enforce_admins": (p.get("enforce_admins") or {}).get("enabled"),
                    "linear_history": (p.get("required_linear_history") or {}).get("enabled"),
                    "allow_force_pushes": (p.get("allow_force_pushes") or {}).get("enabled"),
                }
        return out

    @t.read
    async def list_tags(ctx: Context, repo: str, limit: int = 30) -> list[dict]:
        """Tags, newest first (by creation order on GitHub)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/tags", limit=clamp(limit, 1, 300))
        return [{"name": x["name"], "sha": x["commit"]["sha"][:12]} for x in items]

    @t.write
    async def create_branch(ctx: Context, repo: str, branch: str, from_ref: str = "") -> dict:
        """Create `branch` from `from_ref` (branch, tag or sha; default branch when empty)."""
        c = gh(ctx)
        base = c.repo(repo)
        if not from_ref:
            from_ref = (await c.get_json(base))["default_branch"]
        sha = await resolve_sha(ctx, repo, from_ref)
        ref = await c.post(f"{base}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})
        return {"branch": branch, "sha": (ref.get("object") or {}).get("sha"), "from": from_ref}

    @t.write
    async def rename_branch(ctx: Context, repo: str, branch: str, new_name: str) -> dict:
        """Rename a branch. Open PRs and branch protection are updated by GitHub."""
        c = gh(ctx)
        b = await c.post(f"{c.repo(repo)}/branches/{q(branch)}/rename", {"new_name": new_name})
        return pick(b, "name")

    @t.write
    async def create_tag(ctx: Context, repo: str, tag: str, ref: str, message: str = "") -> dict:
        """Create a tag at `ref` (branch/sha). With `message`, an annotated tag is created."""
        c = gh(ctx)
        base = c.repo(repo)
        sha = await resolve_sha(ctx, repo, ref)
        target = sha
        if message:
            obj = await c.post(f"{base}/git/tags", {"tag": tag, "message": message,
                                                    "object": sha, "type": "commit"})
            target = obj["sha"]
        await c.post(f"{base}/git/refs", {"ref": f"refs/tags/{tag}", "sha": target})
        return {"tag": tag, "commit": sha, "annotated": bool(message)}

    @t.destructive
    async def delete_branch(ctx: Context, repo: str, branch: str) -> str:
        """Delete a branch. Refuses the default branch."""
        c = gh(ctx)
        base = c.repo(repo)
        if branch == (await c.get_json(base))["default_branch"]:
            raise GitHubError(f"Refusing to delete the default branch {branch!r}.")
        await c.delete(f"{base}/git/refs/heads/{qpath(branch)}")
        return f"Deleted branch {branch}"

    @t.destructive
    async def delete_tag(ctx: Context, repo: str, tag: str) -> str:
        """Delete a tag. A release that points at it stays but loses its tag; delete it first."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/git/refs/tags/{qpath(tag)}")
        return f"Deleted tag {tag}"
