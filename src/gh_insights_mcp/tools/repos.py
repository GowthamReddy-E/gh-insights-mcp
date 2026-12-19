"""Repository tools: find, inspect, create, fork, star, settings, collaborators, traffic, hooks."""

from typing import Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import Registrar, clamp, gather_limited, gh, optional, pick


def register(t: Registrar) -> None:
    @t.read
    async def get_repo(ctx: Context, repo: str) -> dict:
        """Repository details: description, visibility, default branch, topics, stats, license,
        languages (bytes per language) and enabled features. `repo` is 'owner/name'."""
        c = gh(ctx)
        base = c.repo(repo)
        r, langs = await gather_limited([c.get_json(base), optional(c.get_json(f"{base}/languages"),
                                                                   {})])
        out = pick(r, "full_name", "description", "homepage", "private", "visibility", "fork",
                   "archived", "is_template", "default_branch", "language", "topics", "license",
                   "stargazers_count", "watchers_count", "forks_count", "open_issues_count",
                   "size", "created_at", "updated_at", "pushed_at", "has_issues", "has_wiki",
                   "has_discussions", "has_projects", "allow_merge_commit", "allow_squash_merge",
                   "allow_rebase_merge", "delete_branch_on_merge", "html_url")
        if r.get("parent"):
            out["forked_from"] = r["parent"].get("full_name")
        out["languages"] = langs
        return out

    @t.read
    async def list_repos(
        ctx: Context, owner: str = "",
        type: Literal["all", "owner", "member", "public", "private", "forks", "sources"] = "all",
        sort: Literal["pushed", "updated", "created", "full_name"] = "pushed", limit: int = 30,
    ) -> dict:
        """List repositories of a user or org (`owner`), or of the authenticated user when empty
        (including private repos and those you collaborate on)."""
        c = gh(ctx)
        if not owner:
            path, params = "/user/repos", {"sort": sort,
                                           "affiliation": "owner,collaborator,organization_member"}
        else:
            o = c.owner(owner)
            kind = (await c.get_json(f"/users/{o}")).get("type")
            path = f"/orgs/{o}/repos" if kind == "Organization" else f"/users/{o}/repos"
            params = {"sort": sort, "type": type}
        items, more = await c.paginate(path, limit=clamp(limit, 1, 300), **params)
        repos = [S.repo(r) for r in items if c.settings.repo_allowed(r.get("full_name", ""))]
        return {"count": len(repos), "truncated": more, "repos": repos}

    @t.read
    async def search_repos(ctx: Context, query: str,
                           sort: Literal["best-match", "stars", "forks", "updated"] = "best-match",
                           limit: int = 20) -> dict:
        """Search repositories with GitHub search syntax, e.g. 'mcp server language:python
        stars:>100', 'org:my-org topic:api archived:false'."""
        params = {"q": query, "per_page": clamp(limit)}
        if sort != "best-match":
            params["sort"] = sort
        data = await gh(ctx).get_json("/search/repositories", **params)
        return {"total_count": data.get("total_count"),
                "items": [S.repo(r) for r in data.get("items", [])]}

    @t.read
    async def list_contributors(ctx: Context, repo: str, limit: int = 30) -> list[dict]:
        """Top contributors by commit count."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/contributors", limit=clamp(limit))
        return [pick(u, "login", "contributions", "type") for u in items]

    @t.read
    async def list_collaborators(ctx: Context, repo: str, limit: int = 50) -> list[dict]:
        """Collaborators and their permission level (needs push access to the repo)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/collaborators", limit=clamp(limit, 1, 300))
        return [{"login": u.get("login"), "role": u.get("role_name")} for u in items]

    @t.read
    async def list_forks(ctx: Context, repo: str, limit: int = 30) -> list[dict]:
        """Forks of a repository, newest first."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/forks", limit=clamp(limit), sort="newest")
        return [S.repo(r) for r in items]

    @t.read
    async def get_repo_traffic(ctx: Context, repo: str) -> dict:
        """Views, clones, top referrers and popular paths for the last 14 days (needs push
        access)."""
        c = gh(ctx)
        base = f"{c.repo(repo)}/traffic"
        views, clones, refs, paths = await gather_limited([
            c.get_json(f"{base}/views"), c.get_json(f"{base}/clones"),
            c.get_json(f"{base}/popular/referrers"), c.get_json(f"{base}/popular/paths"),
        ])
        return {"views": pick(views, "count", "uniques"),
                "clones": pick(clones, "count", "uniques"), "top_referrers": refs[:10],
                "popular_paths": [pick(p, "path", "count", "uniques") for p in paths[:10]]}

    @t.read
    async def list_webhooks(ctx: Context, repo: str) -> list[dict]:
        """Webhooks configured on a repo with their events and last delivery status (admin
        access). Secrets are never returned by GitHub."""
        c = gh(ctx)
        hooks = await c.get_json(f"{c.repo(repo)}/hooks")
        return [{"id": h.get("id"), "active": h.get("active"), "events": h.get("events"),
                 "target": (h.get("config") or {}).get("url"),
                 "last_response": pick(h.get("last_response"), "code", "status")} for h in hooks]

    @t.read
    async def list_starred(ctx: Context, username: str = "", limit: int = 30) -> list[dict]:
        """Repositories starred by a user (yourself when empty), most recently starred first."""
        c = gh(ctx)
        path = f"/users/{c.owner(username)}/starred" if username else "/user/starred"
        items, _ = await c.paginate(path, limit=clamp(limit))
        return [S.repo(r) for r in items]

    @t.write
    async def create_repo(ctx: Context, name: str, org: str = "", description: str = "",
                          private: bool = True, auto_init: bool = True,
                          gitignore_template: str = "", license_template: str = "") -> dict:
        """Create a repository for yourself, or in `org`. Private by default; `auto_init` adds a
        README so the repo has a default branch."""
        c = gh(ctx)
        full = f"{org or await c.viewer()}/{name}"
        c.repo(full)  # validate name + allow-list
        body: dict = {"name": name, "description": description, "private": private,
                      "auto_init": auto_init}
        if gitignore_template:
            body["gitignore_template"] = gitignore_template
        if license_template:
            body["license_template"] = license_template
        path = f"/orgs/{c.owner(org)}/repos" if org else "/user/repos"
        return S.repo(await c.post(path, body))

    @t.write
    async def fork_repo(ctx: Context, repo: str, organization: str = "", name: str = "",
                        default_branch_only: bool = True) -> dict:
        """Fork a repository into your account or `organization`."""
        c = gh(ctx)
        body: dict = {"default_branch_only": default_branch_only}
        if organization:
            body["organization"] = organization
        if name:
            body["name"] = name
        return S.repo(await c.post(f"{c.repo(repo)}/forks", body))

    @t.write
    async def update_repo(
        ctx: Context, repo: str, description: str | None = None, homepage: str | None = None,
        topics: list[str] | None = None, default_branch: str | None = None,
        has_issues: bool | None = None, has_wiki: bool | None = None,
        has_discussions: bool | None = None, delete_branch_on_merge: bool | None = None,
        allow_squash_merge: bool | None = None, allow_merge_commit: bool | None = None,
        allow_rebase_merge: bool | None = None,
    ) -> dict:
        """Change repository settings. Only the fields you pass are changed. Visibility and
        archiving are separate (archive_repo) on purpose."""
        c = gh(ctx)
        base = c.repo(repo)
        fields = {k: v for k, v in {
            "description": description, "homepage": homepage, "default_branch": default_branch,
            "has_issues": has_issues, "has_wiki": has_wiki, "has_discussions": has_discussions,
            "delete_branch_on_merge": delete_branch_on_merge,
            "allow_squash_merge": allow_squash_merge, "allow_merge_commit": allow_merge_commit,
            "allow_rebase_merge": allow_rebase_merge}.items() if v is not None}
        if not fields and topics is None:
            raise GitHubError("Nothing to update: pass at least one field.")
        out: dict = {}
        if fields:
            out = S.repo(await c.patch(base, fields))
        if topics is not None:
            out["topics"] = (await c.put(f"{base}/topics", {"names": topics})).get("names")
        return out

    @t.destructive
    async def archive_repo(ctx: Context, repo: str, archived: bool = True) -> dict:
        """Archive (read-only for everyone) or unarchive a repository. Needs admin."""
        c = gh(ctx)
        return S.repo(await c.patch(c.repo(repo), {"archived": archived}))

    @t.write
    async def star_repo(ctx: Context, repo: str, star: bool = True) -> str:
        """Star (or unstar with star=false) a repository."""
        c = gh(ctx)
        full = c.repo(repo).removeprefix("/repos/")
        if star:
            await c.put(f"/user/starred/{full}")
        else:
            await c.delete(f"/user/starred/{full}")
        return f"{'Starred' if star else 'Unstarred'} {full}"

    @t.write
    async def watch_repo(ctx: Context, repo: str,
                         mode: Literal["watch", "ignore", "unwatch"] = "watch") -> str:
        """Subscribe to (watch), ignore, or unwatch a repository's notifications."""
        c = gh(ctx)
        path = f"{c.repo(repo)}/subscription"
        if mode == "unwatch":
            await c.delete(path)
        else:
            await c.put(path, {"subscribed": mode == "watch", "ignored": mode == "ignore"})
        return f"{mode}: {repo}"

