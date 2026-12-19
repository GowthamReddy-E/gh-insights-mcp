"""Security (read-mostly): code scanning, Dependabot and secret scanning alerts, security
advisories, SBOM. Secret values are never returned. Dismissing alerts is a write."""

from __future__ import annotations

from typing import Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError
from gh_insights_mcp.tools._common import Registrar, clamp, gh, pick


def _scope(ctx: Context, repo: str, org: str) -> str:
    c = gh(ctx)
    if repo:
        return c.repo(repo)
    if org:
        return f"/orgs/{c.owner(org)}"
    raise GitHubError("Pass repo or org.")


def register(t: Registrar) -> None:
    @t.read
    async def list_code_scanning_alerts(
        ctx: Context, repo: str = "", org: str = "",
        state: Literal["open", "closed", "dismissed", "fixed"] = "open",
        severity: Literal["", "critical", "high", "medium", "low", "warning", "note",
                          "error"] = "",
        ref: str = "", limit: int = 50,
    ) -> dict:
        """Code scanning (CodeQL etc.) alerts for a repo or org: rule, severity, file and line."""
        c = gh(ctx)
        items, more = await c.paginate(
            f"{_scope(ctx, repo, org)}/code-scanning/alerts", limit=clamp(limit, 1, 300),
            state=state, severity=severity or None, ref=ref or None)
        out = []
        for a in items:
            rule = a.get("rule") or {}
            loc = ((a.get("most_recent_instance") or {}).get("location") or {})
            out.append({"number": a.get("number"), "state": a.get("state"),
                        "severity": rule.get("security_severity_level") or rule.get("severity"),
                        "rule": rule.get("id"), "description": rule.get("description"),
                        "tool": (a.get("tool") or {}).get("name"),
                        "file": loc.get("path"), "line": loc.get("start_line"),
                        "repo": (a.get("repository") or {}).get("full_name") if org else None,
                        "html_url": a.get("html_url")})
        return {"count": len(out), "truncated": more, "alerts": out}

    @t.read
    async def list_dependabot_alerts(
        ctx: Context, repo: str = "", org: str = "",
        state: Literal["open", "dismissed", "fixed", "auto_dismissed"] = "open",
        severity: Literal["", "critical", "high", "medium", "low"] = "",
        ecosystem: str = "", limit: int = 50,
    ) -> dict:
        """Dependabot alerts (vulnerable dependencies) for a repo or org: package, severity,
        vulnerable range and the first patched version."""
        c = gh(ctx)
        items, more = await c.paginate(
            f"{_scope(ctx, repo, org)}/dependabot/alerts", limit=clamp(limit, 1, 300),
            state=state, severity=severity or None, ecosystem=ecosystem or None)
        out = []
        for a in items:
            adv = a.get("security_advisory") or {}
            vuln = a.get("security_vulnerability") or {}
            out.append({
                "number": a.get("number"), "state": a.get("state"),
                "package": (vuln.get("package") or {}).get("name"),
                "ecosystem": (vuln.get("package") or {}).get("ecosystem"),
                "severity": vuln.get("severity") or adv.get("severity"),
                "summary": adv.get("summary"), "ghsa": adv.get("ghsa_id"),
                "cve": adv.get("cve_id"),
                "vulnerable_range": vuln.get("vulnerable_version_range"),
                "patched": (vuln.get("first_patched_version") or {}).get("identifier"),
                "manifest": (a.get("dependency") or {}).get("manifest_path"),
                "repo": (a.get("repository") or {}).get("full_name") if org else None,
                "html_url": a.get("html_url")})
        return {"count": len(out), "truncated": more, "alerts": out}

    @t.read
    async def list_secret_scanning_alerts(
        ctx: Context, repo: str = "", org: str = "",
        state: Literal["open", "resolved"] = "open", limit: int = 50,
    ) -> dict:
        """Secret scanning alerts (leaked credentials) for a repo or org. The secret itself is
        never returned, only its type and where it was found."""
        c = gh(ctx)
        items, more = await c.paginate(
            f"{_scope(ctx, repo, org)}/secret-scanning/alerts", limit=clamp(limit, 1, 300),
            state=state, hide_secret="true")
        out = [{"number": a.get("number"), "state": a.get("state"),
                "type": a.get("secret_type_display_name") or a.get("secret_type"),
                "validity": a.get("validity"), "created_at": a.get("created_at"),
                "push_protection_bypassed": a.get("push_protection_bypassed"),
                "repo": (a.get("repository") or {}).get("full_name") if org else None,
                "html_url": a.get("html_url")} for a in items]
        return {"count": len(out), "truncated": more, "alerts": out}

    @t.read
    async def list_repo_security_advisories(ctx: Context, repo: str,
                                            state: Literal["", "triage", "draft", "published",
                                                           "closed"] = "") -> list[dict]:
        """Security advisories published or drafted by the repository maintainers."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/security-advisories", limit=100,
                                    state=state or None)
        return [pick(a, "ghsa_id", "cve_id", "summary", "severity", "state", "published_at",
                     "html_url") for a in items]

    @t.read
    async def get_sbom(ctx: Context, repo: str, limit: int = 300) -> dict:
        """Software bill of materials: dependency packages and versions from the dependency
        graph."""
        c = gh(ctx)
        sbom = (await c.get_json(f"{c.repo(repo)}/dependency-graph/sbom")).get("sbom") or {}
        pkgs = sbom.get("packages") or []
        return {"count": len(pkgs), "packages": [
            pick(p, "name", "versionInfo", "licenseConcluded") for p in pkgs[:clamp(limit, 1,
                                                                                    5000)]]}

    @t.write
    async def dismiss_dependabot_alert(
        ctx: Context, repo: str, number: int,
        reason: Literal["fix_started", "inaccurate", "no_bandwidth", "not_used",
                        "tolerable_risk"],
        comment: str = "",
    ) -> dict:
        """Dismiss a Dependabot alert with a reason."""
        c = gh(ctx)
        a = await c.patch(f"{c.repo(repo)}/dependabot/alerts/{int(number)}",
                          {"state": "dismissed", "dismissed_reason": reason,
                           "dismissed_comment": comment})
        return pick(a, "number", "state", "dismissed_reason")

    @t.write
    async def dismiss_code_scanning_alert(
        ctx: Context, repo: str, number: int,
        reason: Literal["false positive", "won't fix", "used in tests"], comment: str = "",
    ) -> dict:
        """Dismiss a code scanning alert with a reason."""
        c = gh(ctx)
        a = await c.patch(f"{c.repo(repo)}/code-scanning/alerts/{int(number)}",
                          {"state": "dismissed", "dismissed_reason": reason,
                           "dismissed_comment": comment})
        return pick(a, "number", "state", "dismissed_reason")
