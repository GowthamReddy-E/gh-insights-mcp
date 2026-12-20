"""Repository and organization administration: collaborators and invitations, teams and members,
webhooks (incl. deliveries), deploy keys, autolinks, environments, Actions/Dependabot secrets,
security and Actions settings, Pages, custom properties, transfer and delete."""

from __future__ import annotations

import base64
import re
from typing import Any, Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubClient, GitHubError, q
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import (
    Registrar,
    clamp,
    gather_limited,
    gh,
    optional,
    org_path,
    pick,
)

RepoPermission = Literal["pull", "triage", "push", "maintain", "admin"]
SecretApp = Literal["actions", "dependabot", "codespaces"]
_SECRET_NAME_RX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _hook_base(c: GitHubClient, repo: str, org: str, *, write: bool = False) -> str:
    if bool(repo) == bool(org):
        raise GitHubError("Pass exactly one of repo ('owner/name') or org.")
    return f"{c.repo(repo)}/hooks" if repo else f"{org_path(c, org, write=write)}/hooks"


def _hook(h: dict) -> dict:
    cfg = h.get("config") or {}
    return {"id": h.get("id"), "active": h.get("active"), "events": h.get("events"),
            "url": cfg.get("url"), "content_type": cfg.get("content_type"),
            "last_response": pick(h.get("last_response"), "code", "status")}


def _secrets_path(c: GitHubClient, app: str, repo: str, org: str, environment: str) -> str:
    if bool(repo) == bool(org):
        raise GitHubError("Pass exactly one of repo ('owner/name') or org.")
    if environment:
        if not repo or app != "actions":
            raise GitHubError("Environment secrets are Actions secrets of a repo: pass repo.")
        return f"{c.repo(repo)}/environments/{q(environment)}/secrets"
    if repo:
        return f"{c.repo(repo)}/{app}/secrets"
    return f"{org_path(c, org, write=True)}/{app}/secrets"


def _check_secret_name(name: str) -> str:
    if not _SECRET_NAME_RX.match(name) or name.upper().startswith("GITHUB_"):
        raise GitHubError(f"Invalid secret name {name!r}: letters, digits and _ only, not "
                          "starting with a digit or GITHUB_.")
    return name


def seal(public_key_b64: str, value: str) -> str:
    """Encrypt a secret for GitHub (libsodium sealed box with the repo/org public key)."""
    from nacl import encoding, public

    key = public.PublicKey(public_key_b64.encode(), encoding.Base64Encoder())
    return base64.b64encode(public.SealedBox(key).encrypt(value.encode())).decode()


def register(t: Registrar) -> None:
    # ---- collaborators & invitations ---------------------------------------------------------

    @t.read
    async def get_collaborator_permission(ctx: Context, repo: str, username: str) -> dict:
        """A user's effective permission on a repo (admin/maintain/write/triage/read/none)."""
        c = gh(ctx)
        p = await c.get_json(f"{c.repo(repo)}/collaborators/{q(username)}/permission")
        return {"user": S.login(p.get("user")) or username, "permission": p.get("permission"),
                "role": p.get("role_name")}

    @t.write
    async def add_collaborator(ctx: Context, repo: str, username: str,
                               permission: RepoPermission = "push") -> str:
        """Invite a user to a repo (or change an existing collaborator's permission). 'push'
        is write access. The user must accept the invitation for new access."""
        c = gh(ctx)
        resp = await c.put(f"{c.repo(repo)}/collaborators/{q(username)}",
                           json={"permission": permission})
        if resp and resp.get("id"):
            return f"Invited {username} ({permission}); invitation id {resp['id']}"
        return f"Set {username}'s permission to {permission}"

    @t.destructive
    async def remove_collaborator(ctx: Context, repo: str, username: str) -> str:
        """Remove a collaborator's access to a repo (they lose access to private repos and
        their forks of them). Confirm with the user."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/collaborators/{q(username)}")
        return f"Removed {username} from {repo}"

    @t.read
    async def list_repo_invitations(ctx: Context, repo: str) -> list[dict]:
        """Pending invitations to a repo (who was invited, with what permission)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/invitations", limit=100)
        return [{"id": i.get("id"), "invitee": S.login(i.get("invitee")),
                 "inviter": S.login(i.get("inviter")), "permission": i.get("permissions"),
                 "created_at": i.get("created_at"), "expired": i.get("expired")}
                for i in items]

    @t.write
    async def cancel_repo_invitation(ctx: Context, repo: str, invitation_id: int) -> str:
        """Withdraw a pending repo invitation."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/invitations/{int(invitation_id)}")
        return f"Cancelled invitation {int(invitation_id)}"

    @t.read
    async def list_my_repo_invitations(ctx: Context) -> list[dict]:
        """Repo invitations waiting for you to accept."""
        c = gh(ctx)
        items, _ = await c.paginate("/user/repository_invitations", limit=100)
        return [{"id": i.get("id"), "repo": (i.get("repository") or {}).get("full_name"),
                 "inviter": S.login(i.get("inviter")), "permission": i.get("permissions")}
                for i in items]

    @t.write
    async def respond_to_repo_invitation(ctx: Context, invitation_id: int,
                                         accept: bool = True) -> str:
        """Accept (or decline) a repo invitation sent to you."""
        c = gh(ctx)
        path = f"/user/repository_invitations/{int(invitation_id)}"
        await (c.patch(path) if accept else c.delete(path))
        return f"{'Accepted' if accept else 'Declined'} invitation {int(invitation_id)}"

    # ---- teams & org members -----------------------------------------------------------------

    @t.write
    async def create_team(ctx: Context, org: str, name: str, description: str = "",
                          privacy: Literal["closed", "secret"] = "closed",
                          parent_team_slug: str = "", maintainers: list[str] | None = None
                          ) -> dict:
        """Create a team in an org ('closed' = visible to org members). maintainers are
        logins that become team maintainers."""
        c = gh(ctx)
        base = org_path(c, org, write=True)
        body: dict[str, Any] = {"name": name, "privacy": privacy}
        if description:
            body["description"] = description
        if maintainers:
            body["maintainers"] = maintainers
        if parent_team_slug:
            parent = await c.get_json(f"{base}/teams/{q(parent_team_slug)}")
            body["parent_team_id"] = parent["id"]
        team = await c.post(f"{base}/teams", json=body)
        return pick(team, "id", "slug", "name", "privacy", "html_url")

    @t.write
    async def set_team_repo_permission(ctx: Context, org: str, team_slug: str, repo: str,
                                       permission: RepoPermission = "push") -> str:
        """Give a team access to a repo, or change its permission."""
        c = gh(ctx)
        path = c.repo(repo).removeprefix("/repos/")
        await c.put(f"/orgs/{c.owner(org)}/teams/{q(team_slug)}/repos/{path}",
                    json={"permission": permission})
        return f"Team {team_slug} now has {permission} on {repo}"

    @t.destructive
    async def remove_team_repo(ctx: Context, org: str, team_slug: str, repo: str) -> str:
        """Remove a team's access to a repo. Confirm with the user."""
        c = gh(ctx)
        path = c.repo(repo).removeprefix("/repos/")
        await c.delete(f"/orgs/{c.owner(org)}/teams/{q(team_slug)}/repos/{path}")
        return f"Removed team {team_slug} from {repo}"

    @t.write
    async def set_team_membership(ctx: Context, org: str, team_slug: str, username: str,
                                  role: Literal["member", "maintainer"] = "member") -> str:
        """Add a user to a team (invites them to the org first if needed) or change role."""
        c = gh(ctx)
        m = await c.put(f"{org_path(c, org, write=True)}/teams/{q(team_slug)}/memberships/"
                        f"{q(username)}", json={"role": role})
        return f"{username} is {m.get('state', 'added')} as {role} of {team_slug}"

    @t.destructive
    async def remove_team_member(ctx: Context, org: str, team_slug: str,
                                 username: str) -> str:
        """Remove a user from a team (they stay in the org). Confirm with the user."""
        c = gh(ctx)
        await c.delete(f"{org_path(c, org, write=True)}/teams/{q(team_slug)}/memberships/"
                       f"{q(username)}")
        return f"Removed {username} from team {team_slug}"

    @t.destructive
    async def set_org_membership(ctx: Context, org: str, username: str,
                                 role: Literal["member", "admin"] = "member") -> str:
        """Invite a user to an org, or change a member's role. 'admin' makes them an org
        owner (full control): confirm with the user."""
        c = gh(ctx)
        m = await c.put(f"{org_path(c, org, write=True)}/memberships/{q(username)}",
                        json={"role": role})
        return f"{username}: {m.get('state')} {m.get('role', role)} of {org}"

    @t.destructive
    async def remove_org_member(ctx: Context, org: str, username: str) -> str:
        """Remove a user from an org: they lose access to all its private repos. Confirm."""
        c = gh(ctx)
        await c.delete(f"{org_path(c, org, write=True)}/members/{q(username)}")
        return f"Removed {username} from {org}"

    # ---- webhooks ------------------------------------------------------------------------------

    @t.write
    async def create_webhook(ctx: Context, url: str, events: list[str] | None = None,
                             repo: str = "", org: str = "", secret: str = "",
                             content_type: Literal["json", "form"] = "json",
                             active: bool = True) -> dict:
        """Create a repo or org webhook. events: e.g. ["push", "pull_request"] (default
        push; ["*"] = everything). secret signs deliveries (X-Hub-Signature-256); it is
        never returned."""
        c = gh(ctx)
        if not url.startswith("https://") and not url.startswith("http://"):
            raise GitHubError("Webhook url must be an http(s) URL.")
        config = {"url": url, "content_type": content_type, "insecure_ssl": "0"}
        if secret:
            config["secret"] = secret
        body = {"name": "web", "active": active, "events": events or ["push"],
                "config": config}
        return _hook(await c.post(_hook_base(c, repo, org, write=True), json=body))

    @t.write
    async def update_webhook(ctx: Context, hook_id: int, repo: str = "", org: str = "",
                             url: str = "", events: list[str] | None = None,
                             active: bool | None = None, secret: str = "") -> dict:
        """Change a webhook's URL, events, secret or active flag (only what you pass)."""
        c = gh(ctx)
        path = f"{_hook_base(c, repo, org, write=True)}/{int(hook_id)}"
        body: dict[str, Any] = {}
        if events is not None:
            body["events"] = events
        if active is not None:
            body["active"] = active
        if url or secret:
            cfg = (await c.get_json(path, cache=False)).get("config") or {}
            config = {"url": url or cfg.get("url"),
                      "content_type": cfg.get("content_type", "json"),
                      "insecure_ssl": cfg.get("insecure_ssl", "0")}
            if secret:
                config["secret"] = secret
            body["config"] = config
        if not body:
            raise GitHubError("Nothing to update: pass url, events, active or secret.")
        return _hook(await c.patch(path, json=body))

    @t.destructive
    async def delete_webhook(ctx: Context, hook_id: int, repo: str = "", org: str = "") -> str:
        """Delete a webhook: the receiving service stops getting events. Confirm."""
        c = gh(ctx)
        await c.delete(f"{_hook_base(c, repo, org, write=True)}/{int(hook_id)}")
        return f"Deleted webhook {int(hook_id)}"

    @t.write
    async def ping_webhook(ctx: Context, hook_id: int, repo: str = "", org: str = "") -> str:
        """Send a 'ping' event to a webhook to test it; see list_webhook_deliveries."""
        c = gh(ctx)
        await c.post(f"{_hook_base(c, repo, org, write=True)}/{int(hook_id)}/pings")
        return f"Ping sent to webhook {int(hook_id)}"

    @t.read
    async def list_webhook_deliveries(ctx: Context, hook_id: int, repo: str = "",
                                      org: str = "", failed_only: bool = False,
                                      limit: int = 30) -> list[dict]:
        """Recent deliveries of a webhook with HTTP status and duration: why didn't my
        service get the event?"""
        c = gh(ctx)
        items, _ = await c.paginate(f"{_hook_base(c, repo, org)}/{int(hook_id)}/deliveries",
                                    limit=clamp(limit, 1, 100))
        out = [{"id": d.get("id"), "event": d.get("event"), "action": d.get("action"),
                "status_code": d.get("status_code"), "status": d.get("status"),
                "delivered_at": d.get("delivered_at"), "duration_s": d.get("duration"),
                "redelivery": d.get("redelivery")} for d in items]
        if failed_only:
            out = [d for d in out if not 200 <= (d["status_code"] or 0) < 300]
        return out

    @t.write
    async def redeliver_webhook_delivery(ctx: Context, hook_id: int, delivery_id: int,
                                         repo: str = "", org: str = "") -> str:
        """Send a past webhook delivery again (e.g. after fixing the receiving service)."""
        c = gh(ctx)
        await c.post(f"{_hook_base(c, repo, org, write=True)}/{int(hook_id)}/deliveries/"
                     f"{int(delivery_id)}/attempts")
        return f"Redelivery of {int(delivery_id)} requested"

    # ---- deploy keys & autolinks ---------------------------------------------------------------

    @t.read
    async def list_deploy_keys(ctx: Context, repo: str) -> list[dict]:
        """SSH deploy keys of a repo (title, read-only or read-write, last used)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/keys", limit=100)
        return [pick(k, "id", "title", "read_only", "verified", "created_at", "last_used")
                for k in items]

    @t.write
    async def add_deploy_key(ctx: Context, repo: str, title: str, public_key: str,
                             read_only: bool = True) -> dict:
        """Add an SSH deploy key (public key, e.g. 'ssh-ed25519 AAAA...'). read_only=False
        lets the key push."""
        c = gh(ctx)
        if not public_key.startswith(("ssh-", "ecdsa-", "sk-")):
            raise GitHubError("public_key must be an OpenSSH public key (ssh-ed25519 ...); "
                              "never pass a private key.")
        k = await c.post(f"{c.repo(repo)}/keys",
                         json={"title": title, "key": public_key, "read_only": read_only})
        return pick(k, "id", "title", "read_only", "created_at")

    @t.destructive
    async def delete_deploy_key(ctx: Context, repo: str, key_id: int) -> str:
        """Delete a deploy key: anything using it loses access. Confirm with the user."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/keys/{int(key_id)}")
        return f"Deleted deploy key {int(key_id)}"

    @t.read
    async def list_autolinks(ctx: Context, repo: str) -> list[dict]:
        """Autolink references (e.g. 'JIRA-123' becomes a link to your tracker)."""
        c = gh(ctx)
        items = await c.get_json(f"{c.repo(repo)}/autolinks")
        return [pick(a, "id", "key_prefix", "url_template", "is_alphanumeric") for a in items]

    @t.write
    async def create_autolink(ctx: Context, repo: str, key_prefix: str, url_template: str,
                              is_alphanumeric: bool = True) -> dict:
        """Link references like 'JIRA-123' to a URL. url_template must contain <num>, e.g.
        'https://jira.example.com/browse/JIRA-<num>'."""
        c = gh(ctx)
        if "<num>" not in url_template:
            raise GitHubError("url_template must contain <num>.")
        a = await c.post(f"{c.repo(repo)}/autolinks", json={
            "key_prefix": key_prefix, "url_template": url_template,
            "is_alphanumeric": is_alphanumeric})
        return pick(a, "id", "key_prefix", "url_template", "is_alphanumeric")

    @t.destructive
    async def delete_autolink(ctx: Context, repo: str, autolink_id: int) -> str:
        """Delete an autolink reference. Confirm with the user."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/autolinks/{int(autolink_id)}")
        return f"Deleted autolink {int(autolink_id)}"

    # ---- environments --------------------------------------------------------------------------

    @t.write
    async def create_or_update_environment(
        ctx: Context, repo: str, name: str, wait_minutes: int | None = None,
        reviewers: list[str] | None = None, prevent_self_review: bool = False,
        protected_branches_only: bool = False,
    ) -> dict:
        """Create or update a deployment environment. reviewers: user logins and/or teams as
        'org/team-slug' who must approve deployments (max 6). protected_branches_only: only
        protected branches may deploy. Passing a field replaces its current value."""
        c = gh(ctx)
        base = c.repo(repo)
        body: dict[str, Any] = {"prevent_self_review": prevent_self_review}
        if wait_minutes is not None:
            body["wait_timer"] = clamp(wait_minutes, 0, 43200)
        if reviewers is not None:
            if len(reviewers) > 6:
                raise GitHubError("An environment can have at most 6 reviewers.")

            async def resolve(r: str) -> dict:
                if "/" in r:
                    org, slug = r.split("/", 1)
                    team = await c.get_json(f"/orgs/{c.owner(org)}/teams/{q(slug)}")
                    return {"type": "Team", "id": team["id"]}
                return {"type": "User", "id": (await c.get_json(f"/users/{q(r)}"))["id"]}

            body["reviewers"] = await gather_limited(resolve(r) for r in reviewers)
        body["deployment_branch_policy"] = (
            {"protected_branches": True, "custom_branch_policies": False}
            if protected_branches_only else None)
        e = await c.put(f"{base}/environments/{q(name)}", json=body)
        return {"name": e.get("name"), "html_url": e.get("html_url"),
                "protection_rules": [r.get("type") for r in e.get("protection_rules") or []],
                "branch_policy": e.get("deployment_branch_policy")}

    @t.destructive
    async def delete_environment(ctx: Context, repo: str, name: str) -> str:
        """Delete a deployment environment with its secrets, variables and protection rules.
        Confirm with the user."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/environments/{q(name)}")
        return f"Deleted environment {name}"

    # ---- secrets & variables -------------------------------------------------------------------

    @t.write
    async def set_secret(ctx: Context, name: str, secret_value: str, repo: str = "",
                         org: str = "", environment: str = "", app: SecretApp = "actions",
                         visibility: Literal["all", "private", "selected"] = "private") -> str:
        """Create or update an encrypted secret (Actions, Dependabot or Codespaces) for a repo,
        a repo environment or an org (visibility applies to org secrets). The value is
        encrypted locally with GitHub's public key and never returned or logged."""
        c = gh(ctx)
        _check_secret_name(name)
        if not secret_value:
            raise GitHubError("secret_value is empty.")
        base = _secrets_path(c, app, repo, org, environment)
        pk = await c.get_json(f"{base}/public-key", cache=False)
        body: dict[str, Any] = {"encrypted_value": seal(pk["key"], secret_value),
                                "key_id": pk["key_id"]}
        if org:
            body["visibility"] = visibility
        await c.put(f"{base}/{q(name)}", json=body)
        where = f"environment {environment} of {repo}" if environment else (repo or org)
        return f"Set {app} secret {name} on {where}"

    @t.destructive
    async def delete_secret(ctx: Context, name: str, repo: str = "", org: str = "",
                            environment: str = "", app: SecretApp = "actions") -> str:
        """Delete an encrypted secret. Workflows that use it will fail. Confirm with the user."""
        c = gh(ctx)
        base = _secrets_path(c, app, repo, org, environment)
        await c.delete(f"{base}/{q(_check_secret_name(name))}")
        return f"Deleted {app} secret {name}"

    @t.destructive
    async def delete_actions_variable(ctx: Context, repo: str, name: str,
                                      environment: str = "") -> str:
        """Delete an Actions configuration variable from a repo or environment. Confirm."""
        c = gh(ctx)
        base = c.repo(repo)
        coll = (f"{base}/environments/{q(environment)}/variables" if environment
                else f"{base}/actions/variables")
        await c.delete(f"{coll}/{q(name)}")
        return f"Deleted variable {name}"

    # ---- security & Actions settings -----------------------------------------------------------

    @t.read
    async def get_security_settings(ctx: Context, repo: str) -> dict:
        """Which security features are on (true/false) for a repo: Dependabot alerts and
        security updates, secret scanning and push protection, private vulnerability
        reporting."""
        c = gh(ctx)
        base = c.repo(repo)

        async def enabled(path: str) -> bool | None:
            try:
                await c.request("GET", f"{base}/{path}")
                return True
            except GitHubError as e:
                return False if e.status == 404 else None

        repo_data, alerts, fixes, pvr = await gather_limited([
            c.get_json(base, cache=False), enabled("vulnerability-alerts"),
            optional(c.get_json(f"{base}/automated-security-fixes", cache=False), {}),
            optional(c.get_json(f"{base}/private-vulnerability-reporting", cache=False), {})])
        sa = repo_data.get("security_and_analysis") or {}
        out: dict[str, Any] = {k: (v or {}).get("status") == "enabled" for k, v in sa.items()}
        out.update({"dependabot_alerts": alerts,
                    "dependabot_security_updates": (fixes or {}).get("enabled"),
                    "private_vulnerability_reporting": (pvr or {}).get("enabled")})
        return out

    @t.write
    async def set_security_settings(
        ctx: Context, repo: str, dependabot_alerts: bool | None = None,
        dependabot_security_updates: bool | None = None,
        private_vulnerability_reporting: bool | None = None,
        secret_scanning: bool | None = None, secret_scanning_push_protection: bool | None = None,
    ) -> dict:
        """Turn repo security features on or off (only the ones you pass). Security updates
        need Dependabot alerts on. Some features need GitHub Advanced Security on private
        repos."""
        c = gh(ctx)
        base = c.repo(repo)
        done: dict[str, bool] = {}
        toggles = [("dependabot_alerts", dependabot_alerts, "vulnerability-alerts"),
                   ("dependabot_security_updates", dependabot_security_updates,
                    "automated-security-fixes"),
                   ("private_vulnerability_reporting", private_vulnerability_reporting,
                    "private-vulnerability-reporting")]
        for key, val, path in toggles:  # sequential: security updates depend on alerts
            if val is not None:
                await (c.put(f"{base}/{path}") if val else c.delete(f"{base}/{path}"))
                done[key] = val
        sa = {k: {"status": "enabled" if v else "disabled"}
              for k, v in (("secret_scanning", secret_scanning),
                           ("secret_scanning_push_protection", secret_scanning_push_protection))
              if v is not None}
        if sa:
            await c.patch(base, json={"security_and_analysis": sa})
            done.update({k: v["status"] == "enabled" for k, v in sa.items()})
        if not done:
            raise GitHubError("Nothing to change: pass at least one setting.")
        return done

    @t.read
    async def get_actions_settings(ctx: Context, repo: str) -> dict:
        """Actions settings of a repo: enabled, which actions are allowed, and the default
        GITHUB_TOKEN permissions for workflows."""
        c = gh(ctx)
        base = c.repo(repo)
        perms, wf = await gather_limited([
            c.get_json(f"{base}/actions/permissions", cache=False),
            optional(c.get_json(f"{base}/actions/permissions/workflow", cache=False), {})])
        return {"enabled": perms.get("enabled"), "allowed_actions": perms.get("allowed_actions"),
                "sha_pinning_required": perms.get("sha_pinning_required"),
                "default_workflow_permissions": wf.get("default_workflow_permissions"),
                "can_approve_pull_request_reviews": wf.get("can_approve_pull_request_reviews")}

    @t.write
    async def set_actions_settings(
        ctx: Context, repo: str, enabled: bool | None = None,
        allowed_actions: Literal["all", "local_only", "selected"] | None = None,
        default_workflow_permissions: Literal["read", "write"] | None = None,
        can_approve_pull_request_reviews: bool | None = None,
    ) -> dict:
        """Change Actions settings (only what you pass): enable/disable Actions, allowed
        actions, default GITHUB_TOKEN permissions ('read' is the safe default), and whether
        workflows may approve PRs."""
        c = gh(ctx)
        base = c.repo(repo)
        if enabled is not None or allowed_actions:
            cur = await c.get_json(f"{base}/actions/permissions", cache=False)
            body: dict[str, Any] = {"enabled": cur.get("enabled") if enabled is None
                                    else enabled}
            if allowed_actions and body["enabled"]:
                body["allowed_actions"] = allowed_actions
            await c.put(f"{base}/actions/permissions", json=body)
        if default_workflow_permissions or can_approve_pull_request_reviews is not None:
            cur = await c.get_json(f"{base}/actions/permissions/workflow", cache=False)
            await c.put(f"{base}/actions/permissions/workflow", json={
                "default_workflow_permissions": default_workflow_permissions
                or cur.get("default_workflow_permissions"),
                "can_approve_pull_request_reviews": cur.get("can_approve_pull_request_reviews")
                if can_approve_pull_request_reviews is None
                else can_approve_pull_request_reviews})
        return await get_actions_settings(ctx, repo)

    # ---- Pages, custom properties --------------------------------------------------------------

    @t.write
    async def configure_pages(ctx: Context, repo: str,
                              build_type: Literal["workflow", "legacy"] = "workflow",
                              branch: str = "", path: Literal["/", "/docs"] = "/",
                              cname: str | None = None, https_enforced: bool | None = None
                              ) -> dict:
        """Enable or reconfigure GitHub Pages. build_type='workflow' deploys from an Actions
        workflow; 'legacy' publishes a branch (branch + path). cname sets a custom domain
        ("" removes it)."""
        c = gh(ctx)
        base = f"{c.repo(repo)}/pages"
        if build_type == "legacy" and not branch:
            raise GitHubError("build_type='legacy' needs branch (e.g. 'gh-pages' or 'main').")
        body: dict[str, Any] = {"build_type": build_type}
        if branch:
            body["source"] = {"branch": branch, "path": path}
        try:
            existing = await c.get_json(base, cache=False)
        except GitHubError as e:
            if e.status != 404:
                raise
            existing = None
        if existing is None:  # create first; cname/https can only be set on an existing site
            await c.post(base, json=body)
        extra: dict[str, Any] = {}
        if cname is not None:
            extra["cname"] = cname or None
        if https_enforced is not None:
            extra["https_enforced"] = https_enforced
        if existing is not None or extra:
            await c.put(base, json={**body, **extra})
        p = await c.get_json(base, cache=False)
        return pick(p, "html_url", "status", "build_type", "source", "cname", "https_enforced")

    @t.read
    async def get_custom_properties(ctx: Context, repo: str) -> list[dict]:
        """Custom property values of a repo (org-defined metadata like team or tier)."""
        c = gh(ctx)
        items = await c.get_json(f"{c.repo(repo)}/properties/values")
        return [{"name": p.get("property_name"), "value": p.get("value")} for p in items]

    @t.write
    async def set_custom_properties(ctx: Context, repo: str, properties: dict[str, Any]
                                    ) -> list[dict]:
        """Set custom property values on a repo, e.g. {"team": "payments", "tier": "1"}.
        null removes a value. Properties must be defined by the org first."""
        c = gh(ctx)
        base = c.repo(repo)
        await c.patch(f"{base}/properties/values", json={"properties": [
            {"property_name": k, "value": v} for k, v in properties.items()]})
        return await get_custom_properties(ctx, repo)

    # ---- transfer & delete ---------------------------------------------------------------------

    @t.destructive
    async def transfer_repo(ctx: Context, repo: str, new_owner: str, new_name: str = "") -> dict:
        """Transfer a repo to another user or org. Links redirect, but access changes.
        Confirm with the user."""
        c = gh(ctx)
        body: dict[str, Any] = {"new_owner": c.owner(new_owner)}
        if new_name:
            body["new_name"] = new_name
        r = await c.post(f"{c.repo(repo)}/transfer", json=body)
        return pick(r, "full_name", "html_url")

    @t.destructive
    async def delete_repo(ctx: Context, repo: str, confirm_name: str) -> str:
        """PERMANENTLY delete a repository with its issues, PRs, wiki and releases. Needs the
        delete_repo scope. confirm_name must repeat the full 'owner/name'. Always confirm with
        the user first; archive_repo is the reversible alternative."""
        c = gh(ctx)
        path = c.repo(repo)
        if confirm_name.strip().lower() != path.removeprefix("/repos/").lower():
            raise GitHubError(f"confirm_name must be exactly {path.removeprefix('/repos/')!r}.")
        await c.delete(path)
        return f"Deleted {path.removeprefix('/repos/')}"
