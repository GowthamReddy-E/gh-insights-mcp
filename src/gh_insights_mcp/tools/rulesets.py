"""Rulesets and branch protection: list/inspect/create/update/delete repository and organization
rulesets, the rules that apply to a branch, rule evaluations (blocked pushes), and classic branch
protection."""

from __future__ import annotations

from typing import Any, Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubClient, GitHubError, q
from gh_insights_mcp.tools._common import Registrar, clamp, gh, org_path, pick

Enforcement = Literal["active", "evaluate", "disabled"]
# Built-in bypass actors: repository admins / organization admins
_REPO_ADMIN = {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}
_ORG_ADMIN = {"actor_id": 1, "actor_type": "OrganizationAdmin", "bypass_mode": "always"}


def _base(c: GitHubClient, repo: str, org: str, *, write: bool = False) -> str:
    """'/repos/o/r/rulesets' or '/orgs/o/rulesets'. Exactly one of repo/org."""
    if bool(repo) == bool(org):
        raise GitHubError("Pass exactly one of repo ('owner/name') or org.")
    if repo:
        return f"{c.repo(repo)}/rulesets"
    return f"{org_path(c, org, write=write)}/rulesets"


def _ruleset(r: dict) -> dict:
    return {
        "id": r.get("id"), "name": r.get("name"), "target": r.get("target"),
        "enforcement": r.get("enforcement"), "source": r.get("source"),
        "source_type": r.get("source_type"), "conditions": r.get("conditions"),
        "rules": [{"type": x.get("type"), **({"parameters": x["parameters"]}
                                             if x.get("parameters") else {})}
                  for x in r.get("rules") or []],
        "bypass_actors": r.get("bypass_actors"),
        "current_user_can_bypass": r.get("current_user_can_bypass"),
        "updated_at": r.get("updated_at"),
        "html_url": ((r.get("_links") or {}).get("html") or {}).get("href"),
    }


def build_rules(*, require_pull_request: bool = False, required_approvals: int = 1,
                dismiss_stale_reviews: bool = False, require_code_owner_review: bool = False,
                require_last_push_approval: bool = False,
                require_conversation_resolution: bool = False,
                required_status_checks: list[str] | None = None,
                strict_status_checks: bool = False, block_force_push: bool = False,
                block_deletion: bool = False, require_linear_history: bool = False,
                require_signed_commits: bool = False, block_creation: bool = False,
                extra_rules: list[dict] | None = None) -> list[dict]:
    """Turn the convenience flags into GitHub ruleset rule objects."""
    rules: list[dict[str, Any]] = []
    if block_deletion:
        rules.append({"type": "deletion"})
    if block_force_push:
        rules.append({"type": "non_fast_forward"})
    if block_creation:
        rules.append({"type": "creation"})
    if require_linear_history:
        rules.append({"type": "required_linear_history"})
    if require_signed_commits:
        rules.append({"type": "required_signatures"})
    if require_pull_request:
        rules.append({"type": "pull_request", "parameters": {
            "required_approving_review_count": clamp(required_approvals, 0, 10),
            "dismiss_stale_reviews_on_push": dismiss_stale_reviews,
            "require_code_owner_review": require_code_owner_review,
            "require_last_push_approval": require_last_push_approval,
            "required_review_thread_resolution": require_conversation_resolution}})
    if required_status_checks:
        rules.append({"type": "required_status_checks", "parameters": {
            "strict_required_status_checks_policy": strict_status_checks,
            "required_status_checks": [{"context": x} for x in required_status_checks]}})
    for r in extra_rules or []:
        if not isinstance(r, dict) or not r.get("type"):
            raise GitHubError(f"Each extra rule needs a 'type': {r!r}")
        rules.append(r)
    return rules


def register(t: Registrar) -> None:
    @t.read
    async def list_rulesets(ctx: Context, repo: str = "", org: str = "",
                            include_parents: bool = True) -> list[dict]:
        """Rulesets of a repo (incl. ones inherited from its org when include_parents) or of an
        org: id, name, target (branch/tag/push), enforcement (active/evaluate/disabled)."""
        c = gh(ctx)
        base = _base(c, repo, org)
        params = {"includes_parents": str(include_parents).lower()} if repo else {}
        items, _ = await c.paginate(base, limit=200, **params)
        return [pick(r, "id", "name", "target", "enforcement", "source_type", "source")
                for r in items]

    @t.read
    async def get_ruleset(ctx: Context, ruleset_id: int, repo: str = "",
                          org: str = "") -> dict:
        """One ruleset in full: conditions (which branches/tags/repos), every rule with its
        parameters, and who can bypass it."""
        c = gh(ctx)
        return _ruleset(await c.get_json(f"{_base(c, repo, org)}/{int(ruleset_id)}"))

    @t.read
    async def get_branch_rules(ctx: Context, repo: str, branch: str) -> list[dict]:
        """Rules that actually apply to a branch, from all rulesets (repo and org), with the
        ruleset each rule comes from. Answers "why was my push / merge blocked?"."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/rules/branches/{q(branch)}", limit=200)
        return [{"type": r.get("type"), "parameters": r.get("parameters"),
                 "ruleset_id": r.get("ruleset_id"), "source": r.get("ruleset_source")}
                for r in items]

    @t.read
    async def list_rule_suites(
        ctx: Context, repo: str = "", org: str = "", ref: str = "",
        result: Literal["all", "pass", "fail", "bypass"] = "all",
        time_period: Literal["hour", "day", "week", "month"] = "day", limit: int = 30,
    ) -> list[dict]:
        """Recent ruleset evaluations (pushes checked against rulesets): who pushed what and
        whether it passed, failed or bypassed. Use result='fail' to find blocked pushes."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{_base(c, repo, org)}/rule-suites",
                                    limit=clamp(limit, 1, 100), ref=ref or None,
                                    rule_suite_result=result, time_period=time_period)
        return [{"id": s.get("id"), "actor": s.get("actor_name"), "ref": s.get("ref"),
                 "repo": s.get("repository_name"), "result": s.get("result"),
                 "evaluation": s.get("evaluation_result"), "pushed_at": s.get("pushed_at"),
                 "after_sha": (s.get("after_sha") or "")[:12]} for s in items]

    @t.write
    async def create_ruleset(
        ctx: Context, name: str, repo: str = "", org: str = "",
        target: Literal["branch", "tag", "push"] = "branch",
        enforcement: Enforcement = "active",
        include: list[str] | None = None, exclude: list[str] | None = None,
        repositories: list[str] | None = None,
        require_pull_request: bool = False, required_approvals: int = 1,
        dismiss_stale_reviews: bool = False, require_code_owner_review: bool = False,
        require_last_push_approval: bool = False,
        require_conversation_resolution: bool = False,
        required_status_checks: list[str] | None = None, strict_status_checks: bool = False,
        block_force_push: bool = True, block_deletion: bool = True,
        require_linear_history: bool = False, require_signed_commits: bool = False,
        block_creation: bool = False, admins_can_bypass: bool = True,
        extra_rules: list[dict] | None = None, bypass_actors: list[dict] | None = None,
    ) -> dict:
        """Create a ruleset (the modern branch/tag protection). Defaults protect the default
        branch against force pushes and deletion; add require_pull_request,
        required_status_checks (check names, e.g. ["test (3.12)"]), signed commits, linear
        history. include/exclude are ref patterns: "~DEFAULT_BRANCH", "~ALL",
        "refs/heads/release/*". Org rulesets: repositories = name patterns (default all).
        enforcement='disabled' saves it without enforcing; 'evaluate' (dry run, reports what
        would be blocked) needs GitHub Enterprise. extra_rules and bypass_actors take raw
        GitHub objects for anything not covered here."""
        c = gh(ctx)
        base = _base(c, repo, org, write=True)
        if target == "push" and not org:
            raise GitHubError("Push rulesets (file path/size rules) are org-level: pass org.")
        default_ref = ["~DEFAULT_BRANCH"] if target == "branch" else ["~ALL"]
        conditions: dict[str, Any] = {}
        if target != "push":
            conditions["ref_name"] = {"include": include or default_ref,
                                      "exclude": exclude or []}
        if org:
            conditions["repository_name"] = {"include": repositories or ["~ALL"],
                                             "exclude": []}
        rules = build_rules(
            require_pull_request=require_pull_request, required_approvals=required_approvals,
            dismiss_stale_reviews=dismiss_stale_reviews,
            require_code_owner_review=require_code_owner_review,
            require_last_push_approval=require_last_push_approval,
            require_conversation_resolution=require_conversation_resolution,
            required_status_checks=required_status_checks,
            strict_status_checks=strict_status_checks, block_force_push=block_force_push,
            block_deletion=block_deletion, require_linear_history=require_linear_history,
            require_signed_commits=require_signed_commits, block_creation=block_creation,
            extra_rules=extra_rules)
        if not rules:
            raise GitHubError("A ruleset needs at least one rule; enable one of the options.")
        actors = list(bypass_actors or [])
        if admins_can_bypass:
            actors.append(_ORG_ADMIN if org else _REPO_ADMIN)
        body = {"name": name, "target": target, "enforcement": enforcement,
                "conditions": conditions, "rules": rules, "bypass_actors": actors}
        return _ruleset(await c.post(base, json=body))

    @t.write
    async def update_ruleset(
        ctx: Context, ruleset_id: int, repo: str = "", org: str = "", name: str = "",
        enforcement: Enforcement | None = None, include: list[str] | None = None,
        exclude: list[str] | None = None, rules: list[dict] | None = None,
        bypass_actors: list[dict] | None = None,
    ) -> dict:
        """Change a ruleset. Only the fields you pass change. rules and bypass_actors REPLACE
        the whole list: get_ruleset first and send the edited list. Common use: switch
        enforcement between 'active' and 'disabled' ('evaluate' needs GitHub Enterprise), or
        add a branch pattern to include."""
        c = gh(ctx)
        path = f"{_base(c, repo, org, write=True)}/{int(ruleset_id)}"
        body: dict[str, Any] = {}
        if name:
            body["name"] = name
        if enforcement:
            body["enforcement"] = enforcement
        if include is not None or exclude is not None:
            current = (await c.get_json(path, cache=False)).get("conditions") or {}
            ref = dict(current.get("ref_name") or {"include": [], "exclude": []})
            if include is not None:
                ref["include"] = include
            if exclude is not None:
                ref["exclude"] = exclude
            body["conditions"] = {**current, "ref_name": ref}
        if rules is not None:
            body["rules"] = build_rules(extra_rules=rules)
        if bypass_actors is not None:
            body["bypass_actors"] = bypass_actors
        if not body:
            raise GitHubError("Nothing to update: pass name, enforcement, include/exclude, "
                              "rules or bypass_actors.")
        return _ruleset(await c.put(path, json=body))

    @t.destructive
    async def delete_ruleset(ctx: Context, ruleset_id: int, repo: str = "",
                             org: str = "") -> str:
        """Delete a ruleset: its protections stop immediately. Confirm with the user; to pause
        a ruleset instead, update_ruleset(enforcement='disabled')."""
        c = gh(ctx)
        await c.delete(f"{_base(c, repo, org, write=True)}/{int(ruleset_id)}")
        return f"Deleted ruleset {int(ruleset_id)}"

    @t.destructive
    async def set_branch_protection(
        ctx: Context, repo: str, branch: str, required_approvals: int | None = 1,
        dismiss_stale_reviews: bool = False, require_code_owner_reviews: bool = False,
        require_last_push_approval: bool = False,
        required_status_checks: list[str] | None = None, strict_status_checks: bool = False,
        enforce_admins: bool = False, require_linear_history: bool = False,
        allow_force_pushes: bool = False, allow_deletions: bool = False,
        require_conversation_resolution: bool = False, lock_branch: bool = False,
    ) -> dict:
        """Set classic branch protection on one branch. REPLACES the branch's current
        protection (get_branch shows it). required_approvals=None means no PR required.
        Rulesets (create_ruleset) are the newer, more flexible option."""
        c = gh(ctx)
        reviews = None
        if required_approvals is not None:
            reviews = {"required_approving_review_count": clamp(required_approvals, 0, 6),
                       "dismiss_stale_reviews": dismiss_stale_reviews,
                       "require_code_owner_reviews": require_code_owner_reviews,
                       "require_last_push_approval": require_last_push_approval}
        checks = ({"strict": strict_status_checks, "contexts": required_status_checks}
                  if required_status_checks else None)
        body = {"required_status_checks": checks, "enforce_admins": enforce_admins,
                "required_pull_request_reviews": reviews, "restrictions": None,
                "required_linear_history": require_linear_history,
                "allow_force_pushes": allow_force_pushes, "allow_deletions": allow_deletions,
                "required_conversation_resolution": require_conversation_resolution,
                "lock_branch": lock_branch}
        p = await c.put(f"{c.repo(repo)}/branches/{q(branch)}/protection", json=body)

        def en(k: str) -> bool | None:
            return (p.get(k) or {}).get("enabled")

        return {"branch": branch,
                "required_approvals": (p.get("required_pull_request_reviews") or {}).get(
                    "required_approving_review_count"),
                "required_status_checks": (p.get("required_status_checks") or {}).get(
                    "contexts"),
                "enforce_admins": en("enforce_admins"),
                "linear_history": en("required_linear_history"),
                "force_pushes": en("allow_force_pushes"), "deletions": en("allow_deletions")}

    @t.destructive
    async def delete_branch_protection(ctx: Context, repo: str, branch: str) -> str:
        """Remove classic branch protection from a branch (anyone with write access can then
        force-push or delete it). Rulesets are not affected. Confirm with the user."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/branches/{q(branch)}/protection")
        return f"Removed branch protection from {branch}"
