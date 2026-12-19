"""Deployments and environments: environments with protection rules, deployments with their latest
status, deployments waiting for approval (approve/reject), GitHub Pages."""

from __future__ import annotations

from typing import Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import Registrar, clamp, gather_limited, gh, optional, pick


def register(t: Registrar) -> None:
    @t.read
    async def list_environments(ctx: Context, repo: str) -> list[dict]:
        """Deployment environments with their protection rules (required reviewers, wait timer,
        branch policy)."""
        c = gh(ctx)
        data = await c.get_json(f"{c.repo(repo)}/environments")
        out = []
        for e in data.get("environments") or []:
            rules = []
            for r in e.get("protection_rules") or []:
                if r.get("type") == "required_reviewers":
                    rules.append({"required_reviewers": [
                        S.login(x.get("reviewer")) or (x.get("reviewer") or {}).get("slug")
                        for x in r.get("reviewers") or []]})
                elif r.get("type") == "wait_timer":
                    rules.append({"wait_minutes": r.get("wait_timer")})
                else:
                    rules.append({"type": r.get("type")})
            out.append({"name": e.get("name"), "protection": rules,
                        "branch_policy": e.get("deployment_branch_policy"),
                        "html_url": e.get("html_url")})
        return out

    @t.read
    async def list_deployments(ctx: Context, repo: str, environment: str = "", ref: str = "",
                               limit: int = 10) -> list[dict]:
        """Recent deployments (newest first) with their latest status (success, failure,
        in_progress, ...): what is deployed where."""
        c = gh(ctx)
        base = c.repo(repo)
        items, _ = await c.paginate(f"{base}/deployments", limit=clamp(limit, 1, 100),
                                    environment=environment or None, ref=ref or None)
        statuses = await gather_limited(
            optional(c.get_json(f"{base}/deployments/{d['id']}/statuses", per_page=1), [])
            for d in items)
        out = []
        for d, st in zip(items, statuses, strict=True):
            latest = st[0] if isinstance(st, list) and st else {}
            out.append({"id": d.get("id"), "environment": d.get("environment"),
                        "ref": d.get("ref"), "sha": (d.get("sha") or "")[:12],
                        "creator": S.login(d.get("creator")), "created_at": d.get("created_at"),
                        "state": latest.get("state"),
                        "environment_url": latest.get("environment_url")})
        return out

    @t.read
    async def list_pending_deployments(ctx: Context, repo: str, run_id: int) -> list[dict]:
        """Environments a workflow run is waiting on for approval, and whether you can
        approve."""
        c = gh(ctx)
        items = await c.get_json(f"{c.repo(repo)}/actions/runs/{int(run_id)}/pending_deployments",
                                 cache=False)
        return [{"environment": (p.get("environment") or {}).get("name"),
                 "environment_id": (p.get("environment") or {}).get("id"),
                 "wait_timer_started_at": p.get("wait_timer_started_at"),
                 "can_approve": p.get("current_user_can_approve"),
                 "reviewers": [S.login(r.get("reviewer")) or (r.get("reviewer") or {}).get("slug")
                               for r in p.get("reviewers") or []]} for p in items]

    @t.destructive
    async def review_pending_deployment(ctx: Context, repo: str, run_id: int,
                                        environment_ids: list[int],
                                        state: Literal["approved", "rejected"],
                                        comment: str = "") -> list[dict]:
        """Approve or reject a run's deployment to protected environments (ids from
        list_pending_deployments). Approving can deploy to production: confirm with the user."""
        c = gh(ctx)
        res = await c.post(f"{c.repo(repo)}/actions/runs/{int(run_id)}/pending_deployments",
                           {"environment_ids": environment_ids, "state": state,
                            "comment": comment})
        return [{"id": d.get("id"), "environment": d.get("environment")} for d in res or []]

    @t.read
    async def get_pages_site(ctx: Context, repo: str) -> dict:
        """GitHub Pages: URL, build status, source branch and the latest build."""
        c = gh(ctx)
        base = c.repo(repo)
        site, build = await gather_limited([c.get_json(f"{base}/pages"),
                                            optional(c.get_json(f"{base}/pages/builds/latest"))])
        out = pick(site, "html_url", "status", "build_type", "cname", "https_enforced", "public")
        out["source"] = site.get("source")
        out["latest_build"] = pick(build, "status", "created_at", "error", "duration")
        return out
