"""Print the README tool tables (markdown) from the registered tools.

Usage: .venv/bin/python scripts/gen_tool_tables.py > /tmp/tables.md
"""

import asyncio
import inspect

from mcp import Client

from gh_insights_mcp.config import Settings
from gh_insights_mcp.server import create_server
from gh_insights_mcp.tools import TOOLSETS

TITLES = {
    "insights": "Insights (one call instead of many; start here)", "users": "Users & account",
    "repos": "Repositories", "branches": "Branches & tags",
    "code": "Code, files & commits", "issues": "Issues", "pulls": "Pull requests",
    "reviews": "Code review", "actions": "GitHub Actions", "releases": "Releases",
    "deployments": "Deployments & environments", "security": "Security",
    "notifications": "Notifications", "discussions": "Discussions",
    "projects": "Projects (v2)", "orgs": "Organizations & teams", "gists": "Gists",
    "rulesets": "Rulesets & branch protection",
    "admin": "Administration (access, webhooks, keys, environments, secrets, settings)",
    "api": "GitHub API passthrough (everything else)",
}


async def main() -> None:
    async with Client(create_server(Settings(_env_file=None, token="x"))) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
    for group, module in TOOLSETS.items():
        src = inspect.getsource(module)
        names = [n for n in tools if f"def {n}(" in src]
        print(f"**{TITLES[group]}** (`{group}`, {len(names)} tools)\n")
        print("| Tool | Description |\n|------|-------------|")
        for n in names:
            t = tools[n]
            mark = " 🛑" if t.annotations.destructive_hint else (
                " ✏️" if not t.annotations.read_only_hint else "")
            first = " ".join(t.description.split("\n\n")[0].split())
            print(f"| `{n}`{mark} | {first} |")
        print()


asyncio.run(main())
