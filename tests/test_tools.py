"""End-to-end tool tests: a real MCP client talks to the server in-process, GitHub is mocked."""

import base64
import io
import json
import zipfile

import httpx
import respx
from mcp import Client

from gh_insights_mcp.tools import PRESETS, TOOLSETS
from tests.conftest import API, GQL, call, call_error, server, tool_names, user

R = f"{API}/repos/o/r"


def body(route, i: int = -1) -> dict:
    return json.loads(route.calls[i].request.content)


# ---- registration / safety --------------------------------------------------------------------

async def test_read_only_mode_keeps_exactly_the_read_only_tools():
    async with Client(server()) as c:
        tools = (await c.list_tools()).tools
    read = {t.name for t in tools if t.annotations.read_only_hint}
    assert {"merge_pull", "delete_branch", "create_issue", "push_files"}.isdisjoint(read)
    assert await tool_names(read_only=True) == read


async def test_every_tool_is_annotated_and_documented():
    async with Client(server()) as c:
        tools = (await c.list_tools()).tools
    assert len(tools) > 150
    for t in tools:
        assert t.annotations is not None and t.annotations.read_only_hint is not None, t.name
        assert t.description and len(t.description) > 10, t.name


async def test_destructive_tools_are_flagged():
    async with Client(server()) as c:
        ann = {t.name: t.annotations for t in (await c.list_tools()).tools}
    for name in ("merge_pull", "delete_branch", "cancel_workflow_run", "delete_release",
                 "review_pending_deployment", "archive_repo", "delete_file", "delete_gist"):
        assert ann[name].destructive_hint is True, name
    assert ann["create_issue"].destructive_hint is False
    assert ann["analyze_pr"].read_only_hint is True


async def test_toolsets_filter_and_prompts():
    names = await tool_names(toolsets="gists")
    assert names == {"list_gists", "get_gist", "create_gist", "update_gist", "delete_gist"}
    async with Client(server(toolsets="gists")) as c:
        assert (await c.list_prompts()).prompts == []
    async with Client(server()) as c:
        prompts = {p.name for p in (await c.list_prompts()).prompts}
    assert {"review_pr", "fix_failing_ci", "triage_issues", "draft_release_notes"} <= prompts


def test_presets_reference_real_groups():
    for preset, groups in PRESETS.items():
        assert set(groups) <= set(TOOLSETS), preset


@respx.mock
async def test_errors_reach_the_model():
    respx.get(f"{API}/repos/o/nope").mock(return_value=httpx.Response(404, json={
        "message": "Not Found"}))
    msg = await call_error("get_repo", {"repo": "o/nope"})
    assert "private repos return 404" in msg


async def test_allow_list_blocks_tools():
    msg = await call_error("get_repo", {"repo": "evil/x"}, allowed_repos="o/*")
    assert "GITHUB_ALLOWED_REPOS" in msg


@respx.mock
async def test_write_tools_are_audited(_isolated_env):
    respx.post(f"{R}/issues").mock(return_value=httpx.Response(201, json={
        "number": 5, "title": "t", "state": "open", "user": user("me")}))
    await call("create_issue", {"repo": "o/r", "title": "t", "body": "b"})
    entry = json.loads(_isolated_env.read_text(encoding="utf-8").splitlines()[-1])
    assert entry["tool"] == "create_issue" and entry["outcome"] == "ok"


# ---- users / repos ----------------------------------------------------------------------------

@respx.mock
async def test_whoami_reports_token_type_and_scopes():
    respx.get(f"{API}/user").mock(return_value=httpx.Response(
        200, json={"login": "me", "type": "User"},
        headers={"x-oauth-scopes": "repo, workflow", "x-ratelimit-remaining": "4999",
                 "x-ratelimit-limit": "5000"}))
    out = await call("whoami")
    assert out["user"]["login"] == "me" and out["scopes"] == ["repo", "workflow"]
    assert out["token_type"] == "classic PAT" and out["rate_limit"]["remaining"] == 4999


@respx.mock
async def test_get_repo_includes_languages():
    respx.get(R).mock(return_value=httpx.Response(200, json={
        "full_name": "o/r", "default_branch": "main", "owner": user("o"),
        "license": {"spdx_id": "MIT"}, "parent": {"full_name": "up/r"}}))
    respx.get(f"{R}/languages").mock(return_value=httpx.Response(200, json={"Python": 100}))
    out = await call("get_repo", {"repo": "o/r"})
    assert out["languages"] == {"Python": 100} and out["license"] == "MIT"
    assert out["forked_from"] == "up/r"


@respx.mock
async def test_list_repos_for_org_respects_allow_list():
    respx.get(f"{API}/users/acme").mock(return_value=httpx.Response(200, json={
        "type": "Organization"}))
    respx.get(f"{API}/orgs/acme/repos").mock(return_value=httpx.Response(200, json=[
        {"full_name": "acme/a"}, {"full_name": "acme/b"}]))
    out = await call("list_repos", {"owner": "acme"}, allowed_repos="acme/a")
    assert [r["full_name"] for r in out["repos"]] == ["acme/a"]


@respx.mock
async def test_update_repo_topics_and_fields():
    patch = respx.patch(R).mock(return_value=httpx.Response(200, json={"full_name": "o/r"}))
    topics = respx.put(f"{R}/topics").mock(return_value=httpx.Response(200, json={
        "names": ["mcp"]}))
    out = await call("update_repo", {"repo": "o/r", "description": "d", "topics": ["mcp"]})
    assert body(patch) == {"description": "d"} and body(topics) == {"names": ["mcp"]}
    assert out["topics"] == ["mcp"]


# ---- branches / code --------------------------------------------------------------------------

@respx.mock
async def test_create_branch_from_default():
    respx.get(R).mock(return_value=httpx.Response(200, json={"default_branch": "main"}))
    respx.get(f"{R}/commits/main").mock(return_value=httpx.Response(200, text="abc123"))
    ref = respx.post(f"{R}/git/refs").mock(return_value=httpx.Response(201, json={
        "object": {"sha": "abc123"}}))
    out = await call("create_branch", {"repo": "o/r", "branch": "feat/x"})
    assert body(ref) == {"ref": "refs/heads/feat/x", "sha": "abc123"}
    assert out["from"] == "main"


@respx.mock
async def test_delete_branch_refuses_default():
    respx.get(R).mock(return_value=httpx.Response(200, json={"default_branch": "main"}))
    msg = await call_error("delete_branch", {"repo": "o/r", "branch": "main"})
    assert "default branch" in msg


@respx.mock
async def test_get_file_contents_with_line_range():
    text = "\n".join(f"line{i}" for i in range(1, 11))
    respx.get(f"{R}/contents/src/a.py").mock(return_value=httpx.Response(200, json={
        "type": "file", "path": "src/a.py", "sha": "s", "size": len(text), "encoding": "base64",
        "content": base64.b64encode(text.encode()).decode()}))
    out = await call("get_file_contents", {"repo": "o/r", "path": "src/a.py", "start_line": 3,
                                           "end_line": 4})
    assert out["content"] == "3: line3\n4: line4" and out["total_lines"] == 10


@respx.mock
async def test_get_tree_filters():
    respx.get(f"{R}/git/trees/main").mock(return_value=httpx.Response(200, json={"tree": [
        {"path": "src/a.py", "type": "blob"}, {"path": "src/b.js", "type": "blob"},
        {"path": "src", "type": "tree"}, {"path": "docs/x.py", "type": "blob"}]}))
    out = await call("get_tree", {"repo": "o/r", "ref": "main", "path_prefix": "src",
                                  "pattern": "*.py"})
    assert out["paths"] == ["src/a.py"]


@respx.mock
async def test_create_or_update_file_looks_up_sha():
    respx.get(f"{R}/contents/README.md").mock(return_value=httpx.Response(200, json={
        "sha": "old", "type": "file"}))
    put = respx.put(f"{R}/contents/README.md").mock(return_value=httpx.Response(200, json={
        "commit": {"sha": "new"}}))
    out = await call("create_or_update_file", {"repo": "o/r", "path": "README.md",
                                               "content": "hi", "message": "docs"})
    b = body(put)
    assert b["sha"] == "old" and base64.b64decode(b["content"]) == b"hi"
    assert out["created"] is False


@respx.mock
async def test_push_files_makes_one_commit():
    respx.get(f"{R}/git/ref/heads/main").mock(return_value=httpx.Response(200, json={
        "object": {"sha": "head"}}))
    respx.get(f"{R}/git/commits/head").mock(return_value=httpx.Response(200, json={
        "tree": {"sha": "tree0"}}))
    respx.post(f"{R}/git/blobs").mock(side_effect=[httpx.Response(201, json={"sha": "b1"}),
                                                   httpx.Response(201, json={"sha": "b2"})])
    tree = respx.post(f"{R}/git/trees").mock(return_value=httpx.Response(201, json={
        "sha": "tree1"}))
    commit = respx.post(f"{R}/git/commits").mock(return_value=httpx.Response(201, json={
        "sha": "c1"}))
    ref = respx.patch(f"{R}/git/refs/heads/main").mock(return_value=httpx.Response(200, json={}))
    out = await call("push_files", {"repo": "o/r", "branch": "main", "message": "m",
                                    "files": {"a.txt": "A", "b/c.txt": "C"},
                                    "delete_paths": ["old.txt"]})
    t = body(tree)
    assert t["base_tree"] == "tree0"
    assert [x["path"] for x in t["tree"]] == ["a.txt", "b/c.txt", "old.txt"]
    assert t["tree"][2]["sha"] is None
    assert body(commit)["parents"] == ["head"] and body(ref) == {"sha": "c1"}
    assert out["commit"] == "c1"


@respx.mock
async def test_compare_refs():
    respx.get(f"{R}/compare/v1...main").mock(return_value=httpx.Response(200, json={
        "status": "ahead", "ahead_by": 2, "behind_by": 0, "total_commits": 2,
        "commits": [{"sha": "a" * 40, "commit": {"message": "feat: x\n\nbody",
                                                 "author": {"name": "J", "date": "d"}}}],
        "files": [{"filename": "f.py", "status": "modified", "additions": 1, "deletions": 0}]}))
    out = await call("compare_refs", {"repo": "o/r", "base": "v1", "head": "main"})
    assert out["ahead_by"] == 2 and out["commits"][0]["message"] == "feat: x"


@respx.mock
async def test_get_commit_checks_combines_runs_and_statuses():
    respx.get(f"{R}/commits/abc/check-runs").mock(return_value=httpx.Response(200, json={
        "check_runs": [{"id": 1, "name": "test", "status": "completed", "conclusion": "failure",
                        "app": {"slug": "github-actions"}},
                       {"id": 2, "name": "lint", "status": "in_progress"}]}))
    respx.get(f"{R}/commits/abc/status").mock(return_value=httpx.Response(200, json={
        "statuses": [{"context": "jenkins", "state": "success"}]}))
    out = await call("get_commit_checks", {"repo": "o/r", "ref": "abc"})
    assert out["state"] == "failure" and out["failing"] == ["test"]
    assert out["pending"] == ["lint"] and out["total"] == 3
    assert [x["name"] for x in out["check_runs"]] == ["test", "lint"]  # green ones: names only
    assert out["check_runs_by_conclusion"] == {"failure": 1, "in_progress": 1}


@respx.mock
async def test_search_code_returns_fragments():
    route = respx.get(f"{API}/search/code").mock(return_value=httpx.Response(200, json={
        "total_count": 1, "items": [{"path": "a.py", "repository": {"full_name": "o/r"},
                                     "text_matches": [{"fragment": "def foo()"}]}]}))
    out = await call("search_code", {"query": "foo repo:o/r"})
    assert out["items"][0]["fragments"] == ["def foo()"]
    assert "text-match" in route.calls[0].request.headers["accept"]


# ---- issues -----------------------------------------------------------------------------------

@respx.mock
async def test_list_issues_excludes_pull_requests():
    respx.get(f"{R}/issues").mock(return_value=httpx.Response(200, json=[
        {"number": 1, "title": "bug", "user": user("a"), "labels": [{"name": "bug"}]},
        {"number": 2, "title": "pr", "pull_request": {}, "user": user("b")}]))
    out = await call("list_issues", {"repo": "o/r", "labels": "bug"})
    assert [i["number"] for i in out["issues"]] == [1]
    assert out["issues"][0]["labels"] == ["bug"] and out["issues"][0]["author"] == "a"


@respx.mock
async def test_get_issue_with_comments_and_links():
    respx.get(f"{R}/issues/7").mock(return_value=httpx.Response(200, json={
        "number": 7, "title": "t", "body": "b", "comments": 1, "user": user("a")}))
    respx.get(f"{R}/issues/7/comments").mock(return_value=httpx.Response(200, json=[
        {"id": 1, "body": "hi", "user": user("b")}]))
    respx.get(f"{R}/issues/7/timeline").mock(return_value=httpx.Response(200, json=[
        {"event": "cross-referenced", "source": {"issue": {
            "number": 9, "title": "fix", "state": "open", "pull_request": {},
            "html_url": "https://github.com/o/r/pull/9"}}}]))
    out = await call("get_issue", {"repo": "o/r", "number": 7})
    assert out["comments"][0]["body"] == "hi"
    assert out["linked"] == [{"number": 9, "title": "fix", "state": "open", "is_pr": True,
                              "repo": "o/r"}]


@respx.mock
async def test_update_issue_close_and_remove_milestone():
    route = respx.patch(f"{R}/issues/3").mock(return_value=httpx.Response(200, json={
        "number": 3, "state": "closed"}))
    await call("update_issue", {"repo": "o/r", "number": 3, "state": "closed",
                                "state_reason": "not_planned", "milestone": 0})
    assert body(route) == {"state": "closed", "state_reason": "not_planned", "milestone": None}


async def test_update_issue_requires_a_field():
    assert "Nothing to update" in await call_error("update_issue", {"repo": "o/r", "number": 1})


@respx.mock
async def test_search_issues_adds_repo():
    respx.get(f"{API}/search/issues").mock(return_value=httpx.Response(200, json={
        "total_count": 1, "items": [{"number": 4, "title": "x",
                                     "html_url": "https://github.com/a/b/issues/4"}]}))
    out = await call("search_issues", {"query": "is:issue"})
    assert out["items"][0]["repo"] == "a/b"


# ---- pulls / reviews --------------------------------------------------------------------------

def _pr(**kw) -> dict:
    pr = {"number": 1, "title": "feat: x", "state": "open", "draft": False, "user": user("dev"),
          "head": {"sha": "h" * 40, "ref": "feat", "label": "o:feat", "repo": {"full_name": "o/r"}},
          "base": {"ref": "main", "repo": {"full_name": "o/r"}}, "node_id": "PR_1",
          "mergeable": True, "mergeable_state": "clean", "changed_files": 1, "additions": 5,
          "deletions": 1, "commits": 1, "body": "desc", "requested_reviewers": []}
    pr.update(kw)
    return pr


@respx.mock
async def test_get_pull_diff_filters_and_caps():
    diff = ("diff --git a/a.py b/a.py\n+x\n" "diff --git a/b.md b/b.md\n+y\n")
    respx.get(f"{R}/pulls/1").mock(return_value=httpx.Response(200, text=diff))
    out = await call("get_pull_diff", {"repo": "o/r", "number": 1, "paths": "*.py"})
    assert out["files"] == 1 and "a.py" in out["diff"] and "b.md" not in out["diff"]


@respx.mock
async def test_create_pull_defaults_base():
    respx.get(R).mock(return_value=httpx.Response(200, json={"default_branch": "main"}))
    route = respx.post(f"{R}/pulls").mock(return_value=httpx.Response(201, json=_pr()))
    await call("create_pull", {"repo": "o/r", "title": "t", "head": "feat"})
    assert body(route)["base"] == "main"


@respx.mock
async def test_merge_pull_with_sha_guard_and_branch_delete():
    merge = respx.put(f"{R}/pulls/1/merge").mock(return_value=httpx.Response(200, json={
        "merged": True, "sha": "m"}))
    respx.get(f"{R}/pulls/1").mock(return_value=httpx.Response(200, json=_pr()))
    delete = respx.delete(f"{R}/git/refs/heads/feat").mock(return_value=httpx.Response(204))
    out = await call("merge_pull", {"repo": "o/r", "number": 1, "expected_head_sha": "abc",
                                    "delete_branch": True})
    assert body(merge) == {"merge_method": "squash", "sha": "abc"}
    assert delete.called and out["deleted_branch"] == "feat"


@respx.mock
async def test_set_pull_draft_uses_graphql():
    respx.get(f"{R}/pulls/1").mock(return_value=httpx.Response(200, json=_pr()))
    gql = respx.post(GQL).mock(return_value=httpx.Response(200, json={"data": {"x": {}}}))
    await call("set_pull_draft", {"repo": "o/r", "number": 1, "draft": False})
    b = body(gql)
    assert "markPullRequestReadyForReview" in b["query"] and b["variables"] == {"id": "PR_1"}


@respx.mock
async def test_create_review_with_inline_comments():
    route = respx.post(f"{R}/pulls/1/reviews").mock(return_value=httpx.Response(200, json={
        "id": 9, "state": "CHANGES_REQUESTED"}))
    await call("create_review", {"repo": "o/r", "number": 1, "event": "REQUEST_CHANGES",
                                 "body": "see comments",
                                 "comments": [{"path": "a.py", "line": 3, "body": "typo"}]})
    assert body(route) == {"event": "REQUEST_CHANGES", "body": "see comments", "comments": [
        {"path": "a.py", "line": 3, "body": "typo", "side": "RIGHT"}]}


@respx.mock
async def test_list_review_threads_unresolved():
    respx.post(GQL).mock(return_value=httpx.Response(200, json={"data": {"repository": {
        "pullRequest": {"reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": [
            {"id": "T1", "isResolved": False, "path": "a.py", "line": 2,
             "comments": {"nodes": [{"databaseId": 5, "author": {"login": "r"}, "body": "?"}]}},
            {"id": "T2", "isResolved": True, "comments": {"nodes": []}}]}}}}}))
    out = await call("list_review_threads", {"repo": "o/r", "number": 1})
    assert out["unresolved"] == 1 and [t["id"] for t in out["threads"]] == ["T1"]


@respx.mock
async def test_list_reviews_latest_decision():
    respx.get(f"{R}/pulls/1/reviews").mock(return_value=httpx.Response(200, json=[
        {"id": 1, "user": user("r"), "state": "CHANGES_REQUESTED"},
        {"id": 2, "user": user("r"), "state": "COMMENTED"},
        {"id": 3, "user": user("s"), "state": "APPROVED"}]))
    out = await call("list_reviews", {"repo": "o/r", "number": 1})
    assert out["latest_by_reviewer"] == {"r": "CHANGES_REQUESTED", "s": "APPROVED"}


# ---- actions ----------------------------------------------------------------------------------

@respx.mock
async def test_get_job_log_errors_mode():
    log = "2026-01-01T00:00:00.0000000Z setup\n" * 30 + \
          "2026-01-01T00:00:00.0000000Z ##[error]tests failed\n"
    respx.get(f"{R}/actions/jobs/5/logs").mock(return_value=httpx.Response(200, text=log))
    out = await call("get_job_log", {"repo": "o/r", "job_id": 5})
    assert out["total_lines"] == 31 and "##[error]tests failed" in out["blocks"][0]["text"]
    assert "2026-01-01" not in out["blocks"][0]["text"]


@respx.mock
async def test_get_job_log_grep_bad_regex():
    respx.get(f"{R}/actions/jobs/5/logs").mock(return_value=httpx.Response(200, text="x"))
    assert "Invalid regex" in await call_error("get_job_log", {"repo": "o/r", "job_id": 5,
                                                               "mode": "grep", "pattern": "("})


@respx.mock
async def test_list_workflow_runs_by_file():
    route = respx.get(f"{R}/actions/workflows/ci.yml/runs").mock(return_value=httpx.Response(
        200, json={"workflow_runs": [{"id": 1, "name": "CI", "conclusion": "failure",
                                      "head_sha": "a" * 40, "actor": user("x")}]}))
    out = await call("list_workflow_runs", {"repo": "o/r", "workflow": ".github/workflows/ci.yml",
                                            "branch": "main", "status": "failure"})
    assert out["runs"][0]["actor"] == "x"
    assert route.calls[0].request.url.params["branch"] == "main"


@respx.mock
async def test_dispatch_workflow_and_wait():
    respx.get(R).mock(return_value=httpx.Response(200, json={"default_branch": "main"}))
    d = respx.post(f"{R}/actions/workflows/deploy.yml/dispatches").mock(
        return_value=httpx.Response(200, json={"workflow_run_id": 77}))
    respx.get(f"{R}/actions/runs/77").mock(return_value=httpx.Response(200, json={
        "id": 77, "status": "completed", "conclusion": "success"}))
    out = await call("dispatch_workflow", {"repo": "o/r", "workflow": "deploy.yml",
                                           "inputs": {"env": "qa"}, "wait": True})
    assert body(d)["inputs"] == {"env": "qa"} and body(d)["ref"] == "main"
    assert out["run_id"] == 77 and out["result"]["conclusion"] == "success"


@respx.mock
async def test_rerun_failed_jobs():
    route = respx.post(f"{R}/actions/runs/9/rerun-failed-jobs").mock(
        return_value=httpx.Response(201))
    await call("rerun_workflow_run", {"repo": "o/r", "run_id": 9})
    assert route.called


@respx.mock
async def test_get_artifact_reads_matching_text_files():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("report.xml", "<testsuite failures='1'/>")
        zf.writestr("bin/app", b"\x00\x01")
    respx.get(f"{R}/actions/artifacts/3/zip").mock(return_value=httpx.Response(
        200, content=buf.getvalue()))
    out = await call("get_artifact", {"repo": "o/r", "artifact_id": 3, "read_files": "*.xml"})
    assert {f["name"] for f in out["files"]} == {"report.xml", "bin/app"}
    assert out["contents"] == {"report.xml": "<testsuite failures='1'/>"}


@respx.mock
async def test_list_actions_secrets_names_only():
    respx.get(f"{R}/actions/secrets").mock(return_value=httpx.Response(200, json={
        "secrets": [{"name": "TOKEN", "updated_at": "d"}]}))
    assert await call("list_actions_secrets", {"repo": "o/r"}) == [{"name": "TOKEN",
                                                                     "updated_at": "d"}]


@respx.mock
async def test_set_actions_variable_creates_when_missing():
    respx.patch(f"{R}/actions/variables/ENV").mock(return_value=httpx.Response(404, json={}))
    post = respx.post(f"{R}/actions/variables").mock(return_value=httpx.Response(201))
    assert "Created" in await call("set_actions_variable", {"repo": "o/r", "name": "ENV",
                                                            "value": "qa"})
    assert body(post) == {"name": "ENV", "value": "qa"}


# ---- releases / deployments / security / misc -------------------------------------------------

@respx.mock
async def test_create_release_is_draft_by_default():
    route = respx.post(f"{R}/releases").mock(return_value=httpx.Response(201, json={
        "id": 1, "tag_name": "v1", "draft": True}))
    await call("create_release", {"repo": "o/r", "tag": "v1", "generate_notes": True})
    b = body(route)
    assert b["draft"] is True and b["generate_release_notes"] is True and b["name"] == "v1"


@respx.mock
async def test_get_latest_release():
    respx.get(f"{R}/releases/latest").mock(return_value=httpx.Response(200, json={
        "id": 1, "tag_name": "v2", "body": "notes", "author": user("rel")}))
    out = await call("get_release", {"repo": "o/r"})
    assert out["tag_name"] == "v2" and out["author"] == "rel"


@respx.mock
async def test_list_deployments_with_status():
    respx.get(f"{R}/deployments").mock(return_value=httpx.Response(200, json=[
        {"id": 1, "environment": "prod", "ref": "main", "sha": "s" * 40}]))
    respx.get(f"{R}/deployments/1/statuses").mock(return_value=httpx.Response(200, json=[
        {"state": "success", "environment_url": "https://app"}]))
    out = await call("list_deployments", {"repo": "o/r"})
    assert out[0]["state"] == "success" and out[0]["environment"] == "prod"


@respx.mock
async def test_dependabot_alerts_flattened():
    respx.get(f"{R}/dependabot/alerts").mock(return_value=httpx.Response(200, json=[{
        "number": 1, "state": "open",
        "security_advisory": {"summary": "RCE", "ghsa_id": "GHSA-1", "severity": "high"},
        "security_vulnerability": {"package": {"name": "lodash", "ecosystem": "npm"},
                                   "severity": "high", "vulnerable_version_range": "< 4.17.21",
                                   "first_patched_version": {"identifier": "4.17.21"}}}]))
    out = await call("list_dependabot_alerts", {"repo": "o/r"})
    a = out["alerts"][0]
    assert a["package"] == "lodash" and a["patched"] == "4.17.21" and a["severity"] == "high"


@respx.mock
async def test_secret_scanning_hides_secret():
    route = respx.get(f"{R}/secret-scanning/alerts").mock(return_value=httpx.Response(
        200, json=[{"number": 1, "secret_type": "aws", "secret": "AKIA..."}]))
    out = await call("list_secret_scanning_alerts", {"repo": "o/r"})
    assert "AKIA" not in json.dumps(out)
    assert route.calls[0].request.url.params["hide_secret"] == "true"


@respx.mock
async def test_notifications_list_and_mark_done():
    respx.get(f"{API}/notifications").mock(return_value=httpx.Response(200, json=[{
        "id": "11", "reason": "review_requested", "unread": True,
        "repository": {"full_name": "o/r"},
        "subject": {"type": "PullRequest", "title": "x", "url": f"{R}/pulls/4"}}]))
    out = await call("list_notifications")
    assert out["notifications"][0]["number"] == "4"
    done = respx.delete(f"{API}/notifications/threads/11").mock(return_value=httpx.Response(204))
    await call("mark_notifications_read", {"thread_id": "11", "done": True})
    assert done.called


@respx.mock
async def test_create_gist():
    route = respx.post(f"{API}/gists").mock(return_value=httpx.Response(201, json={
        "id": "g1", "files": {"a.md": {}}, "public": False}))
    out = await call("create_gist", {"files": {"a.md": "# hi"}})
    assert body(route)["files"] == {"a.md": {"content": "# hi"}} and out["files"] == ["a.md"]


@respx.mock
async def test_update_project_item_status_by_name():
    project = {"id": "P1", "title": "Board", "fields": {"nodes": [
        {"id": "F1", "name": "Status", "dataType": "SINGLE_SELECT",
         "options": [{"id": "O1", "name": "Todo"}, {"id": "O2", "name": "In progress"}]}]}}
    gql = respx.post(GQL).mock(side_effect=[
        httpx.Response(200, json={"data": {"repositoryOwner": {"__typename": "Organization"}}}),
        httpx.Response(200, json={"data": {"organization": {"projectV2": project}}}),
        httpx.Response(200, json={"data": {"updateProjectV2ItemFieldValue": {}}}),
    ])
    out = await call("update_project_item_field", {"owner": "acme", "number": 1,
                                                   "item_id": "I1", "field": "status",
                                                   "value": "in progress"})
    assert out == "Set Status = in progress"
    assert body(gql)["variables"]["v"] == {"singleSelectOptionId": "O2"}


@respx.mock
async def test_list_discussions():
    respx.post(GQL).mock(return_value=httpx.Response(200, json={"data": {"repository": {
        "discussions": {"nodes": [{"number": 1, "title": "Q", "category": {"name": "Q&A"},
                                   "author": {"login": "a"}, "isAnswered": False,
                                   "comments": {"totalCount": 2}, "url": "u"}]}}}}))
    out = await call("list_discussions", {"repo": "o/r"})
    assert out[0]["comments"] == 2 and out[0]["category"] == "Q&A"


@respx.mock
async def test_list_commits_filters_by_path():
    route = respx.get(f"{R}/commits").mock(return_value=httpx.Response(200, json=[
        {"sha": "a" * 40, "author": user("a"), "commit": {"message": "m"}}]))
    out = await call("list_commits", {"repo": "o/r", "path": "src/x.py", "author": "a"})
    assert out["count"] == 1
    params = route.calls[0].request.url.params
    assert params["path"] == "src/x.py" and params["author"] == "a"


async def test_readme_lists_every_tool_with_markers():
    import pathlib

    readme = (pathlib.Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    async with Client(server()) as c:
        for t in (await c.list_tools()).tools:
            mark = " 🛑" if t.annotations.destructive_hint else (
                " ✏️" if not t.annotations.read_only_hint else "")
            assert f"| `{t.name}`{mark} |" in readme, t.name
