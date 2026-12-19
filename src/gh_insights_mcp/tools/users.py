"""Users and account context: who am I, rate limits, user lookup and search."""

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubClient
from gh_insights_mcp.tools._common import Registrar, clamp, gh, pick


def register(t: Registrar) -> None:
    @t.read
    async def whoami(ctx: Context) -> dict:
        """Who the token belongs to, its scopes (classic PATs), the API in use and the remaining
        rate limit. Call first when other tools fail with 401/403."""
        c = gh(ctx)
        out: dict = {"api_url": c.base_url, "web_url": c.web_url,
                     "read_only": c.settings.read_only}
        if c.settings.token:
            resp = await c.request("GET", "/user")
            u = resp.json()
            out["user"] = pick(u, "login", "name", "type", "company", "html_url", "plan")
            scopes = resp.headers.get("x-oauth-scopes")
            out["token_type"] = "classic PAT" if scopes is not None else "fine-grained PAT"
            if scopes:
                out["scopes"] = [s.strip() for s in scopes.split(",") if s.strip()]
        else:
            out["auth"] = f"GitHub App {c.settings.app_id}, installation "
            out["auth"] += str(c.settings.app_installation_id)
        out["rate_limit"] = c.rate_limit
        return out

    @t.read
    async def get_rate_limit(ctx: Context) -> dict:
        """Remaining API quota per resource (core REST, search, graphql, ...)."""
        data = await gh(ctx).get_json("/rate_limit", cache=False)
        return {k: pick(v, "limit", "remaining", "reset", "used")
                for k, v in (data.get("resources") or {}).items()}

    @t.read
    async def get_user(ctx: Context, username: str) -> dict:
        """Public profile of a user or organization."""
        u = await gh(ctx).get_json(f"/users/{GitHubClient.owner(username)}")
        return pick(u, "login", "name", "type", "company", "blog", "location", "bio",
                    "public_repos", "followers", "following", "created_at", "html_url")

    @t.read
    async def search_users(ctx: Context, query: str, limit: int = 20) -> dict:
        """Search users/orgs with GitHub search syntax, e.g. 'jane location:berlin',
        'type:org kubernetes', 'followers:>1000 language:go'."""
        data = await gh(ctx).get_json("/search/users", q=query, per_page=clamp(limit))
        return {"total_count": data.get("total_count"),
                "items": [pick(u, "login", "type", "html_url") for u in data.get("items", [])]}
