"""Live write check: run the write tools against a throwaway repo and read the results back.

Creates <you>/gh-insights-mcp-sandbox (private), exercises issues, labels, milestones, branches,
files, PRs, reviews, merge, releases, tags, variables, discussions and gists, then ARCHIVES the
repo (deleting needs the delete_repo scope; delete it yourself afterwards).

Safety: GITHUB_ALLOWED_REPOS is locked to the sandbox repo, so no tool can touch any other repo.
The script refuses to run if the sandbox already exists (set LIVE_SANDBOX=other-name to use
another name). Gists are created secret and deleted again.

    .venv/bin/python scripts/live_write_check.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from live_check import Runner, need  # noqa: E402
from mcp import Client  # noqa: E402

from gh_insights_mcp.config import Settings  # noqa: E402
from gh_insights_mcp.server import create_server  # noqa: E402

OUT = Path("/tmp/gh-insights-live-write.json")
NOT_TESTED = {
    "fork_repo": "would create a second repo to clean up",
    "dispatch_workflow, rerun_workflow_run, rerun_job, cancel_workflow_run, "
    "delete_workflow_run, set_workflow_enabled": "need a workflow file; the token lacks "
    "the 'workflow' scope to create one",
    "delete_actions_cache": "no caches without workflow runs",
    "review_pending_deployment": "needs a protected environment and a workflow run",
    "dismiss_review": "GitHub doesn't allow approving or rejecting your own PR",
    "dismiss_dependabot_alert, dismiss_code_scanning_alert": "no alerts in a new repo",
    "add_project_item, update_project_item_field, archive_project_item": "token lacks "
    "the 'project' scope",
    "mark_notifications_read, set_thread_subscription": "would change your real inbox",
}


class WriteRunner(Runner):
    async def expect_error(self, tool: str, args: dict, why: str) -> None:
        """A call GitHub is expected to refuse; ok if it fails with a clear message."""
        r = await self.c.call_tool(tool, args)
        text = r.content[0].text if r.content else ""
        crash = text.startswith("Error executing tool") and ":" not in text[21:]
        status = "crash" if crash else "ok"
        note = f"expected refusal ({why}): {text[:90]}" if r.is_error else "succeeded"
        self.results.append({"tool": tool, "args": args, "status": status, "note": note,
                             "chars": 0, "ms": 0, "output": None})
        icon = "💥" if crash else "✔"
        print(f"{icon} {status:9} {tool:32} {'':>7}       {'':>6}     {note[:110]}", flush=True)


def get(d: Any, *path: Any) -> Any:
    for p in path:
        if d is None:
            return None
        d = d[p] if isinstance(d, list) else d.get(p) if isinstance(d, dict) else None
    return d


async def main() -> int:
    base = Settings(audit_log="off")  # validates the token is present
    token_login_probe = create_server(Settings(read_only=True, audit_log="off"))
    async with Client(token_login_probe) as c0:
        me = json.loads((await c0.call_tool("whoami", {})).content[0].text)
    login = me["user"]["login"]
    name = os.environ.get("LIVE_SANDBOX", "gh-insights-mcp-sandbox")
    repo = f"{login}/{name}"
    settings = base.model_copy(update={"allowed_repos": repo, "read_only": False})

    async with Client(create_server(settings)) as client:
        R = WriteRunner(client, set())
        exists = await client.call_tool("get_repo", {"repo": repo})
        if not exists.is_error:
            print(f"{repo} already exists: refusing to touch it. Delete it or set LIVE_SANDBOX.")
            return 2
        print(f"Sandbox: {repo} (allow-list locked to it)\n")

        # ---- repo
        await R.run("create_repo", {"name": name, "description": "gh-insights-mcp live test",
                                    "private": True}, need("full_name"))
        await asyncio.sleep(3)
        await R.run("update_repo", {"repo": repo, "topics": ["sandbox", "mcp"],
                                    "has_discussions": True, "delete_branch_on_merge": True},
                    lambda d: None if sorted(d.get("topics", [])) == ["mcp", "sandbox"]
                    else "topics")
        await R.run("star_repo", {"repo": repo})
        await R.run("star_repo", {"repo": repo, "star": False})
        await R.run("watch_repo", {"repo": repo, "mode": "ignore"})
        await R.run("watch_repo", {"repo": repo, "mode": "unwatch"})

        # ---- files and branches
        await R.run("create_or_update_file", {"repo": repo, "path": "src/app.py",
                                              "content": "def hello():\n    return 'hi'\n",
                                              "message": "add app"},
                    lambda d: None if d.get("created") else "should be a new file")
        await R.run("create_or_update_file", {"repo": repo, "path": "src/app.py",
                                              "content": "def hello():\n    return 'hello'\n",
                                              "message": "update app"},
                    lambda d: None if d.get("created") is False or "created" not in d
                    else "should update")
        await R.run("create_branch", {"repo": repo, "branch": "feature"}, need("sha"))
        await R.run("push_files", {"repo": repo, "branch": "feature", "message": "feature work",
                                   "files": {"src/app.py": "def hello(name):\n"
                                             "    return f'hello {name}'\n",
                                             "docs/usage.md": "# Usage\n"}}, need("commit"))
        content = await R.run("get_file_contents", {"repo": repo, "path": "src/app.py",
                                                    "ref": "feature"}, need("content"))
        if content and "hello {name}" not in content.get("content", ""):
            R.results[-1]["status"] = "check"
            print("?  push_files content not visible on the branch")
        await R.run("create_branch", {"repo": repo, "branch": "tmp"})
        await R.run("rename_branch", {"repo": repo, "branch": "tmp", "new_name": "tmp2"})
        await R.run("delete_branch", {"repo": repo, "branch": "tmp2"})
        await R.expect_error("delete_branch", {"repo": repo, "branch": "main"},
                             "default branch is protected by the tool")
        await R.run("create_tag", {"repo": repo, "tag": "v0.0.1", "ref": "main",
                                   "message": "first tag"}, need("commit"))

        # ---- pull request + review
        pr = await R.run("create_pull", {"repo": repo, "title": "WIP: greet by name",
                                         "head": "feature", "body": "<!-- hidden -->Adds a name",
                                         "draft": True}, need("number"))
        n = get(pr, "number")
        if n:
            await R.run("set_pull_draft", {"repo": repo, "number": n, "draft": False})
            await R.run("update_pull", {"repo": repo, "number": n,
                                        "title": "feat: greet by name"}, need("title"))
            rc = await R.run("add_review_comment", {"repo": repo, "number": n,
                                                    "path": "src/app.py", "line": 2,
                                                    "body": "Maybe use str.format?"}, need("id"))
            if get(rc, "id"):
                await R.run("reply_to_review_comment", {"repo": repo, "number": n,
                                                        "comment_id": rc["id"],
                                                        "body": "f-strings are fine"},
                            need("id"))
            threads = await R.run("list_review_threads", {"repo": repo, "number": n},
                                  need("threads"))
            tid = get(threads, "threads", 0, "id")
            if tid:
                await R.run("resolve_review_thread", {"thread_id": tid})
                after = await R.run("list_review_threads", {"repo": repo, "number": n})
                if after and after.get("unresolved") != 0:
                    R.results[-1]["status"] = "check"
                    print("?  thread still unresolved after resolve_review_thread")
            await R.run("create_review", {"repo": repo, "number": n, "event": "COMMENT",
                                          "body": "Looks good overall",
                                          "comments": [{"path": "docs/usage.md", "line": 1,
                                                        "body": "Add an example?"}]},
                        need("id"))
            await R.expect_error("create_review", {"repo": repo, "number": n,
                                                   "event": "APPROVE"},
                                 "can't approve your own PR")
            await R.expect_error("request_reviewers", {"repo": repo, "number": n,
                                                       "reviewers": [login]},
                                 "can't request the PR author")
            ic = await R.run("add_issue_comment", {"repo": repo, "number": n,
                                                   "body": "Ready for merge"}, need("id"))
            if get(ic, "id"):
                await R.run("update_issue_comment", {"repo": repo, "comment_id": ic["id"],
                                                     "body": "Ready for merge (edited)"})
                await R.run("add_reaction", {"repo": repo, "content": "rocket",
                                             "comment_id": ic["id"]})
                await R.run("delete_issue_comment", {"repo": repo, "comment_id": ic["id"]})
            # make the PR branch behind main, then update it
            await R.run("create_or_update_file", {"repo": repo, "path": "CHANGELOG.md",
                                                  "content": "# Changelog\n",
                                                  "message": "add changelog"})
            await asyncio.sleep(2)
            await R.run("update_pull_branch", {"repo": repo, "number": n})
            await R.expect_error("set_auto_merge", {"repo": repo, "number": n},
                                 "auto-merge needs a repo setting + required checks")
            await asyncio.sleep(4)
            analysis = await R.run("analyze_pr", {"repo": repo, "number": n},
                                   need("attention"))
            if analysis and "<!--" in json.dumps(analysis):
                R.results[-1]["status"] = "check"
            await R.run("merge_pull", {"repo": repo, "number": n, "merge_method": "squash",
                                       "delete_branch": True},
                        lambda d: None if d.get("merged") else "not merged")
            await R.run("get_pull", {"repo": repo, "number": n},
                        lambda d: None if d.get("merged") else "PR not merged")

        # ---- issues, labels, milestones
        await R.run("create_label", {"repo": repo, "name": "p1", "color": "#d73a4a",
                                     "description": "urgent"}, need("name"))
        await R.run("update_label", {"repo": repo, "name": "p1", "new_name": "priority-1"})
        ms = await R.run("create_milestone", {"repo": repo, "title": "v1.0",
                                              "due_on": "2027-01-31T00:00:00Z"}, need("number"))
        parent = await R.run("create_issue", {"repo": repo, "title": "Epic: greeting",
                                              "body": "Tracking issue",
                                              "labels": ["priority-1"],
                                              "milestone": get(ms, "number")},
                             need("number", "milestone"))
        child = await R.run("create_issue", {"repo": repo, "title": "Greet in German"},
                            need("number"))
        p, ch = get(parent, "number"), get(child, "number")
        if p and ch:
            await R.run("add_sub_issue", {"repo": repo, "number": p, "sub_issue_number": ch})
            await R.run("list_sub_issues", {"repo": repo, "number": p},
                        lambda d: None if any(i.get("number") == ch for i in d)
                        else "sub-issue missing")
            await R.run("add_labels", {"repo": repo, "number": ch,
                                       "labels": ["enhancement"]})
            await R.run("remove_label", {"repo": repo, "number": ch, "label": "enhancement"})
            await R.run("add_assignees", {"repo": repo, "number": ch, "assignees": [login]},
                        lambda d: None if login in d.get("assignees", []) else "not assigned")
            await R.run("add_reaction", {"repo": repo, "content": "+1", "issue_number": p})
            await R.run("lock_issue", {"repo": repo, "number": ch, "reason": "resolved"})
            await R.run("lock_issue", {"repo": repo, "number": ch, "lock": False})
            await R.run("update_issue", {"repo": repo, "number": ch, "state": "closed",
                                         "state_reason": "completed"},
                        lambda d: None if d.get("state") == "closed" else "not closed")
            await R.run("get_issue", {"repo": repo, "number": p}, need("title"))
        if get(ms, "number"):
            await R.run("update_milestone", {"repo": repo, "number": ms["number"],
                                             "state": "closed"})
        await R.run("delete_label", {"repo": repo, "name": "priority-1"})

        # ---- releases
        rel = await R.run("create_release", {"repo": repo, "tag": "v0.1.0", "target": "main",
                                             "generate_notes": True},
                          lambda d: None if d.get("draft") else "should be a draft")
        await R.run("generate_release_notes", {"repo": repo, "tag": "v0.2.0"}, need("body"))
        if get(rel, "id"):
            await R.run("update_release", {"repo": repo, "release_id": rel["id"],
                                           "draft": False, "body": "First release"})
            await R.run("get_release", {"repo": repo, "tag": "v0.1.0"},
                        lambda d: None if d.get("body") == "First release" else "body")
            await R.run("release_readiness", {"repo": repo}, need("base"))
            await R.run("delete_release", {"repo": repo, "release_id": rel["id"]})
        await R.run("delete_tag", {"repo": repo, "tag": "v0.1.0"})
        await R.run("delete_tag", {"repo": repo, "tag": "v0.0.1"})

        # ---- actions variables, files
        await R.run("set_actions_variable", {"repo": repo, "name": "DEPLOY_ENV",
                                             "value": "qa"})
        await R.run("set_actions_variable", {"repo": repo, "name": "DEPLOY_ENV",
                                             "value": "prod"})
        await R.run("list_actions_variables", {"repo": repo},
                    lambda d: None if any(v.get("value") == "prod" for v in d) else "value")
        await R.run("delete_file", {"repo": repo, "path": "CHANGELOG.md",
                                    "message": "remove changelog"}, need("commit"))

        # ---- discussions
        cats = await R.run("list_discussion_categories", {"repo": repo})
        qa = next((x for x in cats or [] if x.get("isAnswerable")), None)
        cat = qa or (cats[0] if cats else None)
        if cat:
            disc = await R.run("create_discussion", {"repo": repo, "category": cat["name"],
                                                     "title": "How do I greet?",
                                                     "body": "Question"}, need("number"))
            if get(disc, "number"):
                d = await R.run("get_discussion", {"repo": repo, "number": disc["number"]},
                                need("id"))
                cm = await R.run("add_discussion_comment", {"discussion_id": d["id"],
                                                            "body": "Call hello(name)."},
                                 need("id")) if d else None
                if cm and qa:
                    await R.run("mark_discussion_answer", {"comment_id": cm["id"]})
                    await R.run("get_discussion", {"repo": repo, "number": disc["number"]},
                                lambda x: None if x.get("answered") else "not answered")

        # ---- gists (secret, deleted again)
        g = await R.run("create_gist", {"files": {"hello.py": "print('hi')\n"},
                                        "description": "gh-insights-mcp live test"}, need("id"))
        if get(g, "id"):
            await R.run("update_gist", {"gist_id": g["id"],
                                        "files": {"hello.py": "print('hello')\n"}})
            await R.run("get_gist", {"gist_id": g["id"]},
                        lambda d: None if "hello" in d["files"]["hello.py"]["content"]
                        else "content")
            await R.run("delete_gist", {"gist_id": g["id"]})

        # ---- insights on the sandbox, then archive
        await R.run("summarize_activity", {"repo": repo, "days": 1},
                    lambda d: None if get(d, "merged_prs", "total") else "merged PR not found")
        await R.run("archive_repo", {"repo": repo},
                    lambda d: None if d.get("archived") else "not archived")

    res = R.results
    OUT.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    counts: dict[str, int] = {}
    for r in res:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    write_tools = {r["tool"] for r in res}
    print(f"\n{len(res)} calls ({len(write_tools)} tools): "
          + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print("Not tested:")
    for tools, why in NOT_TESTED.items():
        print(f"  - {tools}: {why}")
    print(f"\nFull outputs: {OUT}")
    print(f"The sandbox is archived. Delete it: https://github.com/{repo}/settings "
          "(Danger Zone -> Delete this repository).")
    return 1 if counts.get("crash") or counts.get("error") or counts.get("check") else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
