"""Live check for the tools that need workflow runs or extra token scopes.

Covers: dispatch_workflow, wait_for_workflow_run, analyze_workflow_failure on a real failure,
rerun_job, rerun_workflow_run, cancel_workflow_run, delete_workflow_run, set_workflow_enabled,
list_run_artifacts/get_artifact, list_actions_caches/delete_actions_cache, deployment approval
(list_pending_deployments, review_pending_deployment, list_deployments, list_environments),
Projects v2 (add_project_item, update_project_item_field, list_project_items,
archive_project_item), gists, fork_repo, and dismiss_dependabot_alert.

Needs a classic token with: repo, workflow, project, gist, delete_repo (read from .env).

Setup that no tool does on purpose (creating environments with reviewers, a project, enabling
Dependabot alerts, deleting repos) uses the REST/GraphQL API directly. Everything is created in a
throwaway PUBLIC repo <you>/gh-insights-mcp-actions-sandbox (environment protection rules need a
public repo on free plans) and deleted at the end, along with the test project and the fork.
GITHUB_ALLOWED_REPOS is locked to the sandbox (plus the fork source and fork for fork_repo).

    .venv/bin/python scripts/live_actions_check.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from live_check import need, nonempty, parse  # noqa: E402
from live_write_check import WriteRunner, get  # noqa: E402
from mcp import Client  # noqa: E402

from gh_insights_mcp.config import Settings  # noqa: E402
from gh_insights_mcp.server import create_server  # noqa: E402

OUT = Path("/tmp/gh-insights-live-actions.json")
API = "https://api.github.com"
FORK_SOURCE = "octocat/Spoon-Knife"

WORKFLOW = """name: sandbox
on:
  workflow_dispatch:
    inputs:
      mode:
        description: ok, fail, slow or deploy
        default: ok
        type: choice
        options: [ok, fail, slow, deploy]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/cache@v4
        with:
          path: cachedir
          key: sandbox-cache-${{ github.run_id }}
      - run: |
          mkdir -p cachedir && echo hi > cachedir/x
          echo "report for ${{ inputs.mode }}" > report.txt
      - uses: actions/upload-artifact@v4
        with:
          name: report
          path: report.txt
      - if: inputs.mode == 'fail'
        run: |
          echo "running the sandbox tests"
          echo "::error file=src/app.py,line=2::sandbox failure: expected hello, got hi"
          exit 1
      - if: inputs.mode == 'slow'
        run: sleep 600
  deploy:
    if: inputs.mode == 'deploy'
    needs: test
    runs-on: ubuntu-latest
    environment: approval
    steps:
      - run: echo deployed
"""


class Api:
    """Raw API calls for setup and cleanup that no tool does on purpose."""

    def __init__(self, token: str) -> None:
        self.h = httpx.AsyncClient(base_url=API, timeout=30, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})

    async def call(self, method: str, path: str, body: Any = None) -> httpx.Response:
        return await self.h.request(method, path, json=body)

    async def gql(self, query: str, variables: dict) -> dict:
        r = await self.h.post("/graphql", json={"query": query, "variables": variables})
        data = r.json()
        if data.get("errors"):
            raise RuntimeError(data["errors"])
        return data["data"]


async def poll(fn, timeout: float, every: float = 5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        res = await fn()
        if res:
            return res
        await asyncio.sleep(every)
    return None


async def main() -> int:
    base = Settings(audit_log="off")
    token = base.token.get_secret_value()
    api = Api(token)
    me = (await api.call("GET", "/user")).json()
    login, uid = me["login"], me["id"]
    name = os.environ.get("LIVE_ACTIONS_SANDBOX", "gh-insights-mcp-actions-sandbox")
    repo = f"{login}/{name}"
    fork = f"{login}/{FORK_SOURCE.split('/')[1]}"
    if (await api.call("GET", f"/repos/{repo}")).status_code == 200:
        print(f"{repo} already exists: refusing to touch it.")
        return 2
    fork_existed = (await api.call("GET", f"/repos/{fork}")).status_code == 200
    settings = base.model_copy(update={
        "allowed_repos": f"{repo},{FORK_SOURCE},{fork}", "read_only": False})
    project_id = None
    R: WriteRunner | None = None
    try:
        async with Client(create_server(settings)) as client:
            R = WriteRunner(client, set())
            print(f"Sandbox: {repo} (public, deleted at the end)\n")
            await R.run("create_repo", {"name": name, "private": False,
                                        "description": "gh-insights-mcp live Actions test"},
                        need("full_name"))
            await asyncio.sleep(3)
            await R.run("push_files", {"repo": repo, "branch": "main", "message": "sandbox",
                                       "files": {".github/workflows/sandbox.yml": WORKFLOW,
                                                 "src/app.py": "def hello():\n"
                                                 "    return 'hi'\n",
                                                 "requirements.txt": "django==2.0\n"}},
                        need("commit"))
            # setup: environment with you as required reviewer, Dependabot alerts on
            env = await api.call("PUT", f"/repos/{repo}/environments/approval", {
                "reviewers": [{"type": "User", "id": uid}], "prevent_self_review": False})
            print(f"  setup: environment 'approval' with required reviewer: HTTP "
                  f"{env.status_code}")
            dep = await api.call("PUT", f"/repos/{repo}/vulnerability-alerts")
            print(f"  setup: Dependabot alerts enabled: HTTP {dep.status_code}")
            await R.run("list_environments", {"repo": repo},
                        lambda d: None if d and d[0].get("protection") else "no protection")

            wf = "sandbox.yml"
            await asyncio.sleep(5)
            await R.run("list_workflows", {"repo": repo},
                        lambda d: None if any(w.get("path", "").endswith(wf) for w in d)
                        else "workflow not found")

            # 1. a failing run: dispatch + wait, then analyse it
            fail = await R.run("dispatch_workflow", {"repo": repo, "workflow": wf,
                                                     "inputs": {"mode": "fail"}, "wait": True,
                                                     "timeout_seconds": 300},
                               lambda d: None if get(d, "result", "conclusion") == "failure"
                               else f"expected failure, got {get(d, 'result')}")
            fail_id = get(fail, "run_id")
            if fail_id:
                analysis = await R.run(
                    "analyze_workflow_failure", {"repo": repo, "run_id": fail_id},
                    lambda d: None if "sandbox failure" in json.dumps(d)
                    else "error message not found in the analysis")
                await R.run("list_run_artifacts", {"repo": repo, "run_id": fail_id},
                            lambda d: None if d else "no artifacts")
                arts = R.results[-1]["output"] or []
                if arts:
                    await R.run("get_artifact", {"repo": repo, "artifact_id": arts[0]["id"],
                                                 "read_files": "*.txt"},
                                lambda d: None if "report for fail" in json.dumps(d)
                                else "artifact content")
                job_id = get(analysis, "failures", 0, "id")
                if job_id:
                    await R.run("rerun_job", {"repo": repo, "job_id": job_id})
                    await asyncio.sleep(8)  # let the new attempt start before waiting
                    await R.run("wait_for_workflow_run", {"repo": repo, "run_id": fail_id,
                                                          "timeout_seconds": 300},
                                lambda d: None if d.get("run_attempt", 1) >= 2
                                else "no second attempt")
                await R.run("rerun_workflow_run", {"repo": repo, "run_id": fail_id})
                await asyncio.sleep(8)
                await R.run("wait_for_workflow_run", {"repo": repo, "run_id": fail_id,
                                                      "timeout_seconds": 300},
                            lambda d: None if d.get("run_attempt", 1) >= 3
                            else "no third attempt")

            # 3. cancel a slow run, then delete it
            slow = await R.run("dispatch_workflow", {"repo": repo, "workflow": wf,
                                                     "inputs": {"mode": "slow"}},
                               need("run_id"))
            slow_id = get(slow, "run_id")
            if slow_id:
                await asyncio.sleep(15)
                await R.run("cancel_workflow_run", {"repo": repo, "run_id": slow_id})
                await R.run("wait_for_workflow_run", {"repo": repo, "run_id": slow_id,
                                                      "timeout_seconds": 180},
                            lambda d: None if d.get("conclusion") == "cancelled"
                            else f"expected cancelled, got {d.get('conclusion')}")
                await R.run("delete_workflow_run", {"repo": repo, "run_id": slow_id})

            # 4. deployment that waits for approval
            dep_run = await R.run("dispatch_workflow", {"repo": repo, "workflow": wf,
                                                        "inputs": {"mode": "deploy"}},
                                  need("run_id"))
            dep_id = get(dep_run, "run_id")
            if dep_id:
                async def pending():
                    r = await client.call_tool("list_pending_deployments",
                                               {"repo": repo, "run_id": dep_id})
                    d = parse(r) if not r.is_error else []
                    return d if isinstance(d, list) and d else None
                envs = await poll(pending, 240)
                await R.run("list_pending_deployments", {"repo": repo, "run_id": dep_id},
                            lambda d: None if d and d[0].get("can_approve")
                            else "nothing pending / can't approve")
                if envs:
                    await R.run("review_pending_deployment", {
                        "repo": repo, "run_id": dep_id,
                        "environment_ids": [envs[0]["environment_id"]], "state": "approved",
                        "comment": "approved by live check"})
                    await R.run("wait_for_workflow_run", {"repo": repo, "run_id": dep_id,
                                                          "timeout_seconds": 300},
                                lambda d: None if d.get("conclusion") == "success"
                                else f"got {d.get('conclusion')}")
                    await R.run("list_deployments", {"repo": repo},
                                lambda d: None if d and d[0].get("environment") == "approval"
                                else "deployment not listed")

            # 2. caches (saved only by successful jobs, e.g. the deploy run)
            caches = await R.run("list_actions_caches", {"repo": repo},
                                 lambda d: None if d.get("caches") else "no caches")
            key = get(caches, "caches", 0, "key")
            if key:
                await R.run("delete_actions_cache", {"repo": repo, "key": key})

            # 5. disable / enable the workflow
            await R.run("set_workflow_enabled", {"repo": repo, "workflow": wf,
                                                 "enabled": False})
            await R.run("list_workflows", {"repo": repo},
                        lambda d: None if d[0].get("state") == "disabled_manually"
                        else f"state {d[0].get('state')}")
            await R.run("set_workflow_enabled", {"repo": repo, "workflow": wf,
                                                 "enabled": True})

            # 6. Projects v2: a temporary project on your account
            viewer = await api.gql("query{viewer{id}}", {})
            proj = await api.gql(
                "mutation($o:ID!,$t:String!){createProjectV2(input:{ownerId:$o,title:$t})"
                "{projectV2{id number}}}",
                {"o": viewer["viewer"]["id"], "t": "gh-insights-mcp live test"})
            project_id = proj["createProjectV2"]["projectV2"]["id"]
            pnum = proj["createProjectV2"]["projectV2"]["number"]
            print(f"  setup: temporary project #{pnum}")
            issue = await R.run("create_issue", {"repo": repo, "title": "Track me"},
                                need("number"))
            await R.run("get_project", {"owner": login, "number": pnum}, need("fields"))
            item = await R.run("add_project_item", {"owner": login, "number": pnum,
                                                    "repo": repo,
                                                    "issue_number": get(issue, "number")},
                               need("item_id"))
            draft = await R.run("add_project_item", {"owner": login, "number": pnum,
                                                     "draft_title": "A draft idea"},
                                need("item_id"))
            if get(item, "item_id"):
                await R.run("update_project_item_field", {
                    "owner": login, "number": pnum, "item_id": item["item_id"],
                    "field": "Status", "value": "In Progress"})
                await R.run("list_project_items", {"owner": login, "number": pnum},
                            lambda d: None if any(i.get("fields", {}).get("Status") ==
                                                  "In Progress" for i in d["items"])
                            else "Status not set")
                await R.run("update_project_item_field", {
                    "owner": login, "number": pnum, "item_id": item["item_id"],
                    "field": "Status", "value": ""})
                await R.expect_error("update_project_item_field", {
                    "owner": login, "number": pnum, "item_id": item["item_id"],
                    "field": "Status", "value": "Nope"}, "unknown option lists the valid ones")
            if get(draft, "item_id"):
                await R.run("archive_project_item", {"owner": login, "number": pnum,
                                                     "item_id": draft["item_id"]})
            await R.run("list_projects", {"owner": login}, nonempty)

            # 7. gists (secret, deleted again)
            g = await R.run("create_gist", {"files": {"hello.py": "print('hi')\n"},
                                            "description": "gh-insights-mcp live test"},
                            need("id"))
            if get(g, "id"):
                await R.run("update_gist", {"gist_id": g["id"],
                                            "files": {"hello.py": "print('hello')\n",
                                                      "extra.md": "# extra\n"}})
                await R.run("get_gist", {"gist_id": g["id"]},
                            lambda d: None if "hello" in d["files"]["hello.py"]["content"]
                            and "extra.md" in d["files"] else "content")
                await R.run("update_gist", {"gist_id": g["id"], "delete_files": ["extra.md"]})
                await R.run("delete_gist", {"gist_id": g["id"]})

            # 8. fork (only if you don't already have one, so we never delete yours)
            if fork_existed:
                print(f"  skip fork_repo: {fork} already exists")
            else:
                await R.run("fork_repo", {"repo": FORK_SOURCE}, need("full_name"))

            # 9. Dependabot: wait for the alert on django==2.0, then dismiss it
            async def alert():
                r = await client.call_tool("list_dependabot_alerts", {"repo": repo})
                d = parse(r) if not r.is_error else {}
                return (d.get("alerts") if isinstance(d, dict) else None) or None
            alerts = await poll(alert, 240, 15)
            if alerts:
                await R.run("list_dependabot_alerts", {"repo": repo, "limit": 5},
                            need("alerts"))
                await R.run("dismiss_dependabot_alert", {
                    "repo": repo, "number": alerts[0]["number"], "reason": "not_used",
                    "comment": "sandbox"},
                    lambda d: None if d.get("state") == "dismissed" else "not dismissed")
            else:
                print("  skip dismiss_dependabot_alert: no alert appeared within 4 minutes")
            await R.run("repo_health", {"repo": repo}, need("ci", "security"))
    finally:
        print("\nCleanup:")
        if project_id:
            try:
                await api.gql("mutation($p:ID!){deleteProjectV2(input:{projectId:$p})"
                              "{clientMutationId}}", {"p": project_id})
                print("  deleted the temporary project")
            except Exception as e:  # report, don't hide
                print(f"  could not delete the project: {e}")
        if not fork_existed and (await api.call("GET", f"/repos/{fork}")).status_code == 200:
            r = await api.call("DELETE", f"/repos/{fork}")
            print(f"  delete fork {fork}: HTTP {r.status_code}")
        r = await api.call("DELETE", f"/repos/{repo}")
        print(f"  delete sandbox {repo}: HTTP {r.status_code}")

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
