"""Tool modules. Each module exposes `register(t: Registrar)`; add new ones to TOOLSETS."""

from mcp.server.mcpserver import MCPServer

from gh_insights_mcp.audit import AuditLog
from gh_insights_mcp.tools import (
    actions,
    admin,
    api,
    branches,
    code,
    deployments,
    discussions,
    gists,
    insights,
    issues,
    notifications,
    orgs,
    projects,
    pulls,
    releases,
    repos,
    reviews,
    rulesets,
    security,
    users,
)
from gh_insights_mcp.tools._common import Registrar

# Toolset name (used in GITHUB_TOOLSETS) -> module
TOOLSETS = {
    "insights": insights,
    "users": users,
    "repos": repos,
    "branches": branches,
    "code": code,
    "issues": issues,
    "pulls": pulls,
    "reviews": reviews,
    "actions": actions,
    "releases": releases,
    "deployments": deployments,
    "security": security,
    "notifications": notifications,
    "discussions": discussions,
    "projects": projects,
    "orgs": orgs,
    "gists": gists,
    "rulesets": rulesets,
    "admin": admin,
    "api": api,
}

# Presets usable in GITHUB_TOOLSETS (can be mixed with group names)
PRESETS = {
    "dev": ["insights", "users", "repos", "branches", "code", "pulls", "reviews", "actions"],
    "review": ["insights", "users", "code", "pulls", "reviews"],
    "triage": ["insights", "users", "issues", "pulls", "actions", "notifications"],
    "ci": ["insights", "users", "actions", "deployments", "code"],
    "release": ["insights", "users", "repos", "branches", "code", "releases", "actions"],
    "planning": ["insights", "users", "issues", "projects", "discussions"],
    "security": ["insights", "users", "repos", "security", "rulesets"],
    "admin": ["insights", "users", "repos", "branches", "rulesets", "admin", "orgs", "security"],
    "all": list(TOOLSETS),
}


def expand_toolsets(names: list[str]) -> list[str]:
    """Expand presets ('dev') into group names, keeping order and dropping duplicates."""
    out: list[str] = []
    for n in names:
        for g in PRESETS.get(n, [n]):
            if g not in out:
                out.append(g)
    return out


def register_all(mcp: MCPServer, read_only: bool = False, toolsets: list[str] | None = None,
                 audit: AuditLog | None = None) -> None:
    t = Registrar(mcp, read_only, audit)
    for name, module in TOOLSETS.items():
        if not toolsets or name in toolsets:
            module.register(t)
