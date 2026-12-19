"""Live check for the rulesets, admin and api toolsets against real GitHub.

Creates a throwaway PUBLIC repo <you>/gh-insights-mcp-admin-sandbox (rulesets and Pages need a
public repo on free plans), exercises rulesets, branch protection, secrets, environments,
webhooks, deploy keys, autolinks, security/Actions settings, Pages and the API passthrough, then
deletes the repo with delete_repo (and again via the API if that failed). GITHUB_ALLOWED_REPOS is
locked to the sandbox. Team/org-member tools and transfer_repo need an org and are not run.

Needs a token with repo, admin:repo_hook and delete_repo (read from .env).

    .venv/bin/python scripts/live_admin_check.py
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from live_actions_check import Api, poll  # noqa: E402
from live_check import need  # noqa: E402
from live_write_check import WriteRunner, get  # noqa: E402
from mcp import Client  # noqa: E402

from gh_insights_mcp.config import Settings  # noqa: E402
from gh_insights_mcp.server import create_server  # noqa: E402

OUT = Path("/tmp/gh-insights-live-admin.json")


def has(pred, why: str):
    return lambda d: None if pred(d) else why


def ssh_public_key() -> str:
    with tempfile.TemporaryDirectory() as d:
        key = Path(d) / "k"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "sandbox",
                        "-f", str(key)], check=True)
        return (key.with_suffix(".pub")).read_text(encoding="utf-8").strip()


async def main() -> int:
    base = Settings(audit_log="off")
    api = Api(base.token.get_secret_value())
    login = (await api.call("GET", "/user")).json()["login"]
    name = os.environ.get("LIVE_ADMIN_SANDBOX", "gh-insights-mcp-admin-sandbox")
    repo = f"{login}/{name}"
    if (await api.call("GET", f"/repos/{repo}")).status_code == 200:
        print(f"{repo} already exists: refusing to touch it.")
        return 2
    settings = base.model_copy(update={"allowed_repos": repo, "read_only": False})
    R: WriteRunner | None = None
    try:
        async with Client(create_server(settings)) as client:
            R = WriteRunner(client, set())
            print(f"Sandbox: {repo} (public, deleted at the end)\n")
            await R.run("create_repo", {"name": name, "private": False,
                                        "description": "gh-insights-mcp live admin test"},
                        need("full_name"))
            await asyncio.sleep(2)

            # ---- rulesets
            rs = await R.run("create_ruleset", {
                "repo": repo, "name": "protect-main", "require_pull_request": True,
                "required_approvals": 1, "required_status_checks": ["test"],
                "require_linear_history": True}, need("id", "rules"))
            rid = get(rs, "id")
            await R.run("list_rulesets", {"repo": repo},
                        has(lambda d: any(r.get("id") == rid for r in d), "ruleset missing"))
            await R.run("get_ruleset", {"repo": repo, "ruleset_id": rid},
                        has(lambda d: len(d.get("rules", [])) == 5, "expected 5 rules"))
            await R.run("get_branch_rules", {"repo": repo, "branch": "main"},
                        has(lambda d: {"pull_request", "required_status_checks"}
                            <= {r["type"] for r in d}, "rules not applied to main"))
            await R.run("update_ruleset", {"repo": repo, "ruleset_id": rid,
                                           "enforcement": "disabled",
                                           "include": ["~DEFAULT_BRANCH", "refs/heads/rel/*"]},
                        has(lambda d: d.get("enforcement") == "disabled"
                            and "refs/heads/rel/*" in get(d, "conditions", "ref_name", "include"),
                            "not updated"))
            await R.run("list_rule_suites", {"repo": repo})
            await R.run("delete_ruleset", {"repo": repo, "ruleset_id": rid})

            # ---- classic branch protection
            await R.run("set_branch_protection", {
                "repo": repo, "branch": "main", "required_approvals": 1,
                "required_status_checks": ["test"], "allow_force_pushes": False},
                has(lambda d: d.get("required_approvals") == 1, "protection not set"))
            await R.run("get_branch", {"repo": repo, "branch": "main"},
                        has(lambda d: d.get("protected"), "branch not protected"))
            await R.run("delete_branch_protection", {"repo": repo, "branch": "main"})

            # ---- secrets, variables, environments
            await R.run("set_secret", {"repo": repo, "name": "SANDBOX_SECRET",
                                       "secret_value": "not-a-real-secret"})
            await R.run("list_actions_secrets", {"repo": repo},
                        has(lambda d: any(s.get("name") == "SANDBOX_SECRET" for s in d),
                            "secret not listed"))
            await R.run("set_secret", {"repo": repo, "app": "dependabot", "name": "DEP_SECRET",
                                       "secret_value": "x"})
            await R.run("delete_secret", {"repo": repo, "app": "dependabot",
                                          "name": "DEP_SECRET"})
            await R.run("delete_secret", {"repo": repo, "name": "SANDBOX_SECRET"})
            await R.run("create_or_update_environment", {
                "repo": repo, "name": "prod", "reviewers": [login], "wait_minutes": 1,
                "protected_branches_only": True},
                has(lambda d: "required_reviewers" in d.get("protection_rules", []),
                    "reviewer rule missing"))
            await R.run("set_secret", {"repo": repo, "environment": "prod", "name": "ENV_SECRET",
                                       "secret_value": "x"})
            await R.run("list_actions_secrets", {"repo": repo, "environment": "prod"},
                        has(lambda d: any(s.get("name") == "ENV_SECRET" for s in d),
                            "env secret missing"))
            await R.run("set_actions_variable", {"repo": repo, "name": "SANDBOX_VAR",
                                                 "value": "1"})
            await R.run("delete_actions_variable", {"repo": repo, "name": "SANDBOX_VAR"})
            await R.run("delete_environment", {"repo": repo, "name": "prod"})

            # ---- webhooks
            hook = await R.run("create_webhook", {
                "repo": repo, "url": "https://example.com/gh-insights-sandbox",
                "events": ["push"], "secret": "sandbox"}, need("id"))
            hid = get(hook, "id")
            await R.run("ping_webhook", {"repo": repo, "hook_id": hid})

            async def deliveries():
                r = await client.call_tool("list_webhook_deliveries",
                                           {"repo": repo, "hook_id": hid})
                return not r.is_error and r.structured_content and \
                    r.structured_content.get("result")

            await poll(deliveries, 30, 3)
            ds = await R.run("list_webhook_deliveries", {"repo": repo, "hook_id": hid},
                             has(bool, "no deliveries"))
            if ds:
                await R.run("redeliver_webhook_delivery", {"repo": repo, "hook_id": hid,
                                                           "delivery_id": ds[0]["id"]})
            await R.run("update_webhook", {"repo": repo, "hook_id": hid,
                                           "events": ["push", "pull_request"]},
                        has(lambda d: "pull_request" in d.get("events", []), "not updated"))
            await R.run("list_webhooks", {"repo": repo})
            await R.run("delete_webhook", {"repo": repo, "hook_id": hid})

            # ---- deploy keys, autolinks
            key = await R.run("add_deploy_key", {"repo": repo, "title": "sandbox",
                                                 "public_key": ssh_public_key()}, need("id"))
            await R.run("list_deploy_keys", {"repo": repo}, has(bool, "no keys"))
            await R.run("delete_deploy_key", {"repo": repo, "key_id": get(key, "id")})
            al = await R.run("create_autolink", {
                "repo": repo, "key_prefix": "SBX-",
                "url_template": "https://example.com/t/SBX-<num>"}, need("id"))
            await R.run("list_autolinks", {"repo": repo}, has(bool, "no autolinks"))
            await R.run("delete_autolink", {"repo": repo, "autolink_id": get(al, "id")})

            # ---- access
            await R.run("get_collaborator_permission", {"repo": repo, "username": login},
                        has(lambda d: d.get("permission") == "admin", "owner is not admin"))
            await R.run("list_repo_invitations", {"repo": repo})
            await R.run("list_my_repo_invitations", {})
            await R.expect_error("add_collaborator", {"repo": repo, "username": login},
                                 "the owner can't be invited")

            # ---- settings
            await R.run("set_security_settings", {
                "repo": repo, "dependabot_alerts": True, "dependabot_security_updates": True,
                "private_vulnerability_reporting": True})
            await R.run("get_security_settings", {"repo": repo},
                        has(lambda d: d.get("dependabot_alerts") is True
                            and d.get("private_vulnerability_reporting") is True,
                            "settings not applied"))
            await R.run("set_actions_settings", {"repo": repo,
                                                 "default_workflow_permissions": "read"},
                        has(lambda d: d.get("default_workflow_permissions") == "read",
                            "not applied"))
            await R.run("get_actions_settings", {"repo": repo}, need("enabled"))
            await R.run("configure_pages", {"repo": repo, "build_type": "legacy",
                                            "branch": "main"}, need("html_url"))
            await R.expect_error("get_custom_properties", {"repo": repo},
                                 "custom properties are org-only")

            # ---- API passthrough
            await R.run("github_api_request", {"method": "PUT", "path": f"/repos/{repo}/topics",
                                               "body": {"names": ["sandbox", "mcp"]}})
            await R.run("github_api_get", {"path": f"/repos/{repo}/topics"},
                        has(lambda d: sorted(get(d, "data", "names") or []) == ["mcp", "sandbox"],
                            "topics not set"))
            await R.expect_error("github_graphql", {"query": "{ viewer { login } }"},
                                 "raw GraphQL is off while the allow-list is set")
            await R.expect_error("github_api_get", {"path": "/search/code"},
                                 "allow-list blocks non-repo paths")

            # raw GraphQL without an allow-list, read-only server (nothing can change)
            ro = base.model_copy(update={"read_only": True, "toolsets": "api"})
            async with Client(create_server(ro)) as ro_client:
                R2 = WriteRunner(ro_client, set())
                await R2.run("github_graphql", {
                    "query": "query($o:String!,$n:String!){repository(owner:$o,name:$n)"
                             "{repositoryTopics(first:5){nodes{topic{name}}}}}",
                    "variables": {"o": login, "n": name}},
                    has(lambda d: len(get(d, "data", "repository", "repositoryTopics",
                                          "nodes") or []) == 2, "topics not visible"))
                R.results += R2.results

            # ---- delete with the tool itself
            await R.expect_error("delete_repo", {"repo": repo, "confirm_name": name},
                                 "confirm_name must be owner/name")
            await R.run("delete_repo", {"repo": repo, "confirm_name": repo})
    finally:
        print("\nCleanup:")
        r = await api.call("GET", f"/repos/{repo}")
        if r.status_code == 200:
            r = await api.call("DELETE", f"/repos/{repo}")
            print(f"  delete sandbox {repo}: HTTP {r.status_code}")
        else:
            print(f"  {repo} is gone (deleted by delete_repo)")

    res = R.results if R else []
    OUT.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    counts: dict[str, int] = {}
    for r in res:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"\n{len(res)} calls ({len({r['tool'] for r in res})} tools): "
          + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print(f"Full outputs: {OUT}")
    return 1 if counts.get("crash") or counts.get("error") or counts.get("check") else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
