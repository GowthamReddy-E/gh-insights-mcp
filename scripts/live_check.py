"""Live check: run every read-only tool against the real GitHub API and report what works.

Safe by design: the server is created with read_only=True, so no tool that changes GitHub is even
registered. The token is read from GITHUB_TOKEN in the environment or from .env (never printed).

    .venv/bin/python scripts/live_check.py                     # public sample repo + your repo
    LIVE_REPO=owner/name .venv/bin/python scripts/live_check.py  # a richer repo of your choice
    .venv/bin/python scripts/live_check.py --only analyze_pr,my_work

Targets:
  LIVE_REPO       a public repo with PRs, Actions runs, releases and discussions (default cli/cli)
  LIVE_OWN_REPO   a repo you own, for tools that need push/admin access
                  (default <you>/gh-insights-mcp)

Results go to the terminal (one line per tool) and in full to /tmp/gh-insights-live.json.
Statuses:
  ok        the tool worked and its output looks right
  no-access GitHub said 403/404 for a feature the token or repo doesn't have (expected sometimes)
  error     GitHub rejected the request for another reason (e.g. 422): possibly a bug
  crash     an unexpected exception inside the tool: a bug
  check     the tool ran, but the output is missing something it should have: possibly a bug
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)  # so .env in the project root is found
sys.path.insert(0, str(ROOT / "src"))

from mcp import Client  # noqa: E402

from gh_insights_mcp.config import Settings  # noqa: E402
from gh_insights_mcp.server import create_server  # noqa: E402

OUT = Path("/tmp/gh-insights-live.json")


def parse(r) -> Any:
    sc = r.structured_content
    if sc is not None:
        return sc.get("result", sc) if set(sc) == {"result"} else sc
    text = r.content[0].text if r.content else ""
    try:
        return json.loads(text)
    except ValueError:
        return text


def classify(text: str) -> str:
    if text.startswith("Error executing tool") and ":" not in text[len("Error executing tool"):]:
        return "crash"
    low = text.lower()
    if any(s in low for s in (" 403", " 404", "not found", "no published release",
                              "no failed runs", "lacks permission", "lacks a scope",
                              "is not in github_allowed")):
        return "no-access"
    return "error"


class Runner:
    def __init__(self, client: Client, only: set[str]) -> None:
        self.c = client
        self.only = only
        self.results: list[dict] = []

    async def run(self, tool: str, args: dict, check: Callable[[Any], str | None] | None = None
                  ) -> Any:
        if self.only and tool not in self.only:
            return None
        start = time.monotonic()
        try:
            r = await self.c.call_tool(tool, args)
        except Exception as e:  # transport-level failure
            self._add(tool, args, "crash", f"{type(e).__name__}: {e}", None, start)
            return None
        data = parse(r)
        if r.is_error:
            text = r.content[0].text if r.content else ""
            self._add(tool, args, classify(text), text[:300], None, start)
            return None
        problem = None
        if check:
            try:
                problem = check(data)
            except Exception as e:  # the check itself tripped over unexpected output
                problem = f"unexpected output shape: {type(e).__name__}: {e}"
        self._add(tool, args, "check" if problem else "ok", problem or "", data, start)
        return data

    def _add(self, tool, args, status, note, data, start) -> None:
        size = len(json.dumps(data, default=str)) if data is not None else 0
        ms = round((time.monotonic() - start) * 1000)
        self.results.append({"tool": tool, "args": args, "status": status, "note": note,
                             "chars": size, "ms": ms, "output": data})
        icon = {"ok": "✔", "no-access": "–", "error": "✘", "crash": "💥", "check": "?"}[status]
        line = f"{icon} {status:9} {tool:32} {size:>7} chars {ms:>6} ms"
        print(line + (f"  {note[:110]}" if note else ""), flush=True)


def need(*keys: str) -> Callable[[Any], str | None]:
    """Check that a dict output has these (non-empty) keys."""
    def check(d: Any) -> str | None:
        if not isinstance(d, dict):
            return f"expected an object, got {type(d).__name__}"
        missing = [k for k in keys if d.get(k) in (None, "", [], {})]
        return f"missing/empty: {', '.join(missing)}" if missing else None
    return check


def nonempty(d: Any) -> str | None:
    if isinstance(d, dict):
        lists = [v for v in d.values() if isinstance(v, list)]
        return None if any(lists) or not lists else "all lists empty"
    return None if d else "empty result"


async def main(only: set[str]) -> int:
    try:
        settings = Settings(read_only=True, audit_log="off")
    except Exception as e:
        print(f"Settings error: {e}\nPut GITHUB_TOKEN=... in .env in {ROOT} (it is gitignored).")
        return 2
    repo = os.environ.get("LIVE_REPO", "cli/cli")
    async with Client(create_server(settings)) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        print(f"Server loaded {len(names)} tools (read-only). Sample repo: {repo}\n")
        R = Runner(client, only)

        me = await R.run("whoami", {}, need("user", "rate_limit"))
        login = (me or {}).get("user", {}).get("login") if isinstance(me, dict) else None
        own = os.environ.get("LIVE_OWN_REPO") or (f"{login}/gh-insights-mcp" if login else repo)
        print(f"  (as {login or '?'}; own repo: {own})\n")

        # ---- users / orgs
        await R.run("get_rate_limit", {}, need("core"))
        await R.run("get_user", {"username": repo.split("/")[0]}, need("login"))
        await R.run("search_users", {"query": "type:org github", "limit": 3}, need("items"))
        orgs = await R.run("list_my_orgs", {})
        org = orgs[0]["login"] if isinstance(orgs, list) and orgs else None
        if org:
            await R.run("get_org", {"org": org}, need("login"))
            await R.run("list_org_members", {"org": org, "limit": 5})
            teams = await R.run("list_teams", {"org": org, "limit": 5})
            if isinstance(teams, list) and teams:
                await R.run("list_team_members", {"org": org, "team_slug": teams[0]["slug"]})
                await R.run("list_team_repos", {"org": org, "team_slug": teams[0]["slug"]})

        # ---- repos
        info = await R.run("get_repo", {"repo": repo}, need("full_name", "default_branch",
                                                            "languages"))
        branch = (info or {}).get("default_branch", "main") if isinstance(info, dict) else "main"
        await R.run("list_repos", {"limit": 5}, need("repos"))
        await R.run("list_repos", {"owner": repo.split("/")[0], "limit": 5}, need("repos"))
        await R.run("search_repos", {"query": "mcp server language:python", "limit": 3},
                    need("items"))
        await R.run("list_contributors", {"repo": repo, "limit": 5}, nonempty)
        await R.run("list_forks", {"repo": repo, "limit": 3}, nonempty)
        await R.run("list_starred", {"limit": 3})
        await R.run("list_collaborators", {"repo": own})
        await R.run("get_repo_traffic", {"repo": own}, need("views"))
        await R.run("list_webhooks", {"repo": own})

        # ---- branches / code
        await R.run("list_branches", {"repo": repo, "limit": 5}, need("branches"))
        await R.run("get_branch", {"repo": repo, "branch": branch}, need("sha"))
        tags = await R.run("list_tags", {"repo": repo, "limit": 3}, nonempty)
        tree = await R.run("get_tree", {"repo": repo, "pattern": "*.md", "limit": 20},
                           need("paths"))
        await R.run("list_directory", {"repo": repo}, nonempty)
        await R.run("get_readme", {"repo": repo, "max_chars": 500}, need("content"))
        some_file = (tree or {}).get("paths", ["README.md"])[0] if isinstance(tree, dict) \
            else "README.md"
        await R.run("get_file_contents", {"repo": repo, "path": some_file, "start_line": 1,
                                          "end_line": 5}, need("content", "total_lines"))
        commits = await R.run("list_commits", {"repo": repo, "limit": 3}, need("commits"))
        await R.run("list_commits", {"repo": repo, "path": some_file, "limit": 2},
                    need("commits"))
        sha = commits["commits"][0]["sha"] if isinstance(commits, dict) and commits.get(
            "commits") else branch
        await R.run("get_commit", {"repo": repo, "sha": sha, "max_patch_chars": 300},
                    need("sha", "files"))
        await R.run("get_commit_checks", {"repo": repo, "ref": branch}, need("state"))
        if isinstance(tags, list) and len(tags) >= 2:
            await R.run("compare_refs", {"repo": repo, "base": tags[1]["name"],
                                         "head": tags[0]["name"]}, need("commits"))
        await R.run("search_code", {"query": f"README repo:{repo}", "limit": 3}, need("items"))
        await R.run("search_commits", {"query": f"fix repo:{repo}", "limit": 3}, need("items"))
        await R.run("get_blame", {"repo": repo, "path": some_file, "end_line": 10},
                    need("ranges"))

        # ---- issues
        issues = await R.run("list_issues", {"repo": repo, "limit": 5}, need("issues"))
        await R.run("search_issues", {"query": f"repo:{repo} is:issue is:open", "limit": 3},
                    need("items"))
        num = issues["issues"][0]["number"] if isinstance(issues, dict) and issues.get(
            "issues") else None
        if num:
            await R.run("get_issue", {"repo": repo, "number": num, "comments_limit": 3},
                        need("title"))
            await R.run("list_issue_comments", {"repo": repo, "number": num, "limit": 3})
            await R.run("list_sub_issues", {"repo": repo, "number": num})
        await R.run("list_labels", {"repo": repo}, nonempty)
        await R.run("list_milestones", {"repo": repo, "state": "all"})

        # ---- pulls / reviews
        pulls = await R.run("list_pulls", {"repo": repo, "limit": 5}, need("pulls"))
        pr = pulls["pulls"][0]["number"] if isinstance(pulls, dict) and pulls.get("pulls") \
            else None
        if pr:
            await R.run("get_pull", {"repo": repo, "number": pr}, need("head_sha", "base"))
            await R.run("get_pull_diff", {"repo": repo, "number": pr, "max_chars": 3000},
                        need("diff"))
            await R.run("list_pull_files", {"repo": repo, "number": pr}, need("files"))
            await R.run("list_pull_commits", {"repo": repo, "number": pr}, nonempty)
            await R.run("get_pull_checks", {"repo": repo, "number": pr}, need("state"))
            await R.run("list_reviews", {"repo": repo, "number": pr})
            await R.run("list_review_threads", {"repo": repo, "number": pr,
                                                "unresolved_only": False})
            await R.run("list_review_comments", {"repo": repo, "number": pr, "limit": 5})
            await R.run("analyze_pr", {"repo": repo, "number": pr},
                        need("pr", "size", "ci", "reviews", "attention"))

        # ---- actions
        await R.run("list_workflows", {"repo": repo}, nonempty)
        runs = await R.run("list_workflow_runs", {"repo": repo, "limit": 5}, need("runs"))
        failed = await R.run("list_workflow_runs", {"repo": repo, "status": "failure",
                                                    "limit": 1})
        run_id = runs["runs"][0]["id"] if isinstance(runs, dict) and runs.get("runs") else None
        if isinstance(failed, dict) and failed.get("runs"):
            run_id = failed["runs"][0]["id"]
        if run_id:
            await R.run("get_workflow_run", {"repo": repo, "run_id": run_id}, need("jobs"))
            jobs = await R.run("list_run_jobs", {"repo": repo, "run_id": run_id}, nonempty)
            if isinstance(jobs, list) and jobs:
                job = next((j for j in jobs if j.get("conclusion") == "failure"), jobs[0])
                await R.run("get_job_log", {"repo": repo, "job_id": job["id"]},
                            need("total_lines"))
                await R.run("get_job_log", {"repo": repo, "job_id": job["id"], "mode": "grep",
                                            "pattern": "error|fail"}, need("total_lines"))
            arts = await R.run("list_run_artifacts", {"repo": repo, "run_id": run_id})
            if isinstance(arts, list):
                small = [a for a in arts if not a.get("expired")
                         and a.get("size_in_bytes", 0) < 5_000_000]
                if small:
                    await R.run("get_artifact", {"repo": repo, "artifact_id": small[0]["id"]},
                                need("files"))
            await R.run("wait_for_workflow_run", {"repo": repo, "run_id": run_id,
                                                  "timeout_seconds": 0}, need("state"))
            await R.run("list_pending_deployments", {"repo": repo, "run_id": run_id})
        await R.run("analyze_workflow_failure", {"repo": repo},
                    need("run", "jobs_failed"))
        await R.run("list_actions_secrets", {"repo": own})
        await R.run("list_actions_variables", {"repo": own})
        await R.run("list_actions_caches", {"repo": own})
        await R.run("list_runners", {"repo": own})

        # ---- releases / deployments
        rels = await R.run("list_releases", {"repo": repo, "limit": 3}, nonempty)
        await R.run("get_release", {"repo": repo}, need("tag_name"))
        if isinstance(rels, list) and rels:
            await R.run("get_release", {"repo": repo, "tag": rels[0]["tag_name"]},
                        need("tag_name"))
        await R.run("generate_release_notes", {"repo": own, "tag": "v9.9.9"}, need("body"))
        await R.run("list_environments", {"repo": repo})
        await R.run("list_deployments", {"repo": repo, "limit": 3})
        await R.run("get_pages_site", {"repo": repo})

        # ---- security
        for t in ("list_dependabot_alerts", "list_code_scanning_alerts",
                  "list_secret_scanning_alerts"):
            await R.run(t, {"repo": own, "limit": 5})
        await R.run("list_repo_security_advisories", {"repo": repo})
        await R.run("get_sbom", {"repo": repo, "limit": 5}, need("packages"))

        # ---- inbox / gists / discussions / projects
        await R.run("list_notifications", {"limit": 5})
        gists = await R.run("list_gists", {"limit": 3})
        if isinstance(gists, list) and gists:
            await R.run("get_gist", {"gist_id": gists[0]["id"]}, need("files"))
        await R.run("list_discussion_categories", {"repo": repo})
        discs = await R.run("list_discussions", {"repo": repo, "limit": 3})
        if isinstance(discs, list) and discs:
            await R.run("get_discussion", {"repo": repo, "number": discs[0]["number"],
                                           "comments_limit": 3}, need("title"))
        projects = await R.run("list_projects", {"owner": login or repo.split("/")[0],
                                                 "include_closed": True})
        if isinstance(projects, list) and projects:
            await R.run("get_project", {"owner": login, "number": projects[0]["number"]},
                        need("fields"))
            await R.run("list_project_items", {"owner": login,
                                               "number": projects[0]["number"]})

        # ---- other insights
        await R.run("list_failing_workflows", {"repo": repo}, need("repos_checked"))
        if org:
            await R.run("list_failing_workflows", {"org": org, "max_repos": 5},
                        need("repos_checked"))
        await R.run("repo_health", {"repo": repo}, need("repo", "activity", "ci", "flags"))
        await R.run("release_readiness", {"repo": repo}, need("base", "head", "suggested_bump"))
        await R.run("my_work", {}, need("user"))
        await R.run("find_code_owners", {"repo": repo, "path": some_file},
                    need("recent_committers"))
        await R.run("summarize_activity", {"repo": repo, "days": 7}, need("repo"))

    res = R.results
    OUT.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    tested = {r["tool"] for r in res}
    counts: dict[str, int] = {}
    for r in res:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    read_tools = names
    print(f"\n{len(res)} calls, {len(tested)}/{len(read_tools)} read tools exercised: "
          + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    skipped = sorted(read_tools - tested)
    if skipped and not only:
        print(f"Not exercised (no suitable data in the sample repos): {', '.join(skipped)}")
    print(f"Full outputs: {OUT}")
    return 1 if counts.get("crash") or counts.get("error") or counts.get("check") else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", default="", help="comma-separated tool names")
    a = ap.parse_args()
    sys.exit(asyncio.run(main({x.strip() for x in a.only.split(",") if x.strip()})))
