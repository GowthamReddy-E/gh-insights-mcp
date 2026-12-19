"""Organizations and teams: your orgs, org profile, members, teams, team members and repos."""

from __future__ import annotations

from typing import Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import q
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import Registrar, clamp, gh, pick


def register(t: Registrar) -> None:
    @t.read
    async def list_my_orgs(ctx: Context) -> list[dict]:
        """Organizations you belong to."""
        items, _ = await gh(ctx).paginate("/user/orgs", limit=300)
        return [pick(o, "login", "description") for o in items]

    @t.read
    async def get_org(ctx: Context, org: str) -> dict:
        """Organization profile and counts."""
        c = gh(ctx)
        o = await c.get_json(f"/orgs/{c.owner(org)}")
        return pick(o, "login", "name", "description", "blog", "location", "public_repos",
                    "total_private_repos", "followers", "plan", "created_at", "html_url",
                    "two_factor_requirement_enabled")

    @t.read
    async def list_org_members(ctx: Context, org: str,
                               role: Literal["all", "admin", "member"] = "all",
                               limit: int = 100) -> list[str]:
        """Logins of organization members (optionally only admins)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"/orgs/{c.owner(org)}/members", limit=clamp(limit, 1, 1000),
                                    role=role)
        return [u["login"] for u in items]

    @t.read
    async def list_teams(ctx: Context, org: str, limit: int = 100) -> list[dict]:
        """Teams of an organization (slug, name, privacy, parent)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"/orgs/{c.owner(org)}/teams", limit=clamp(limit, 1, 500))
        return [{**pick(x, "slug", "name", "description", "privacy"),
                 "parent": (x.get("parent") or {}).get("slug")} for x in items]

    @t.read
    async def list_team_members(ctx: Context, org: str, team_slug: str, limit: int = 100
                                ) -> list[str]:
        """Logins of a team's members (including child teams)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"/orgs/{c.owner(org)}/teams/{q(team_slug)}/members",
                                    limit=clamp(limit, 1, 1000))
        return [u["login"] for u in items]

    @t.read
    async def list_team_repos(ctx: Context, org: str, team_slug: str, limit: int = 100
                              ) -> list[dict]:
        """Repositories a team has access to, with its permission."""
        c = gh(ctx)
        items, _ = await c.paginate(f"/orgs/{c.owner(org)}/teams/{q(team_slug)}/repos",
                                    limit=clamp(limit, 1, 1000))
        return [{**S.repo(r), "role": r.get("role_name")} for r in items]
