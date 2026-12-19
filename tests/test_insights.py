"""Insight tools: one call that combines many API requests."""

import json

import httpx
import pytest
import respx

from gh_insights_mcp.tools.insights import _kind, codeowners_for
from tests.conftest import API, GQL, call, call_error, user

R = f"{API}/repos/o/r"
SHA = "h" * 40
LOG = ("2026-01-01T00:00:00.0000000Z Run pytest\n"
       "2026-01-01T00:00:00.0000000Z FAILED tests/test_x.py::test_y - AssertionError\n"
       "2026-01-01T00:00:00.0000000Z ##[error]Process completed with exit code 1.\n")


def _pr() -> dict:
    return {"number": 1, "title": "feat: x", "state": "open", "draft": False, "user": user("dev"),
            "head": {"sha": SHA, "ref": "feat", "repo": {"full_name": "o/r"}},
            "base": {"ref": "main", "repo": {"full_name": "o/r"}}, "mergeable": False,
            "mergeable_state": "dirty", "changed_files": 2, "additions": 30, "deletions": 4,
            "commits": 2, "body": "desc", "requested_reviewers": [user("rev")]}


def _mock_failed_job(job_id: int = 55) -> None:
    respx.get(f"{R}/actions/jobs/{job_id}").mock(return_value=httpx.Response(200, json={
        "id": job_id, "name": "test", "conclusion": "failure",
        "steps": [{"name": "Run tests", "conclusion": "failure"}]}))
    respx.get(f"{R}/actions/jobs/{job_id}/logs").mock(return_value=httpx.Response(200, text=LOG))
    respx.get(f"{R}/check-runs/{job_id}/annotations").mock(return_value=httpx.Response(
        200, json=[{"annotation_level": "failure", "path": "tests/test_x.py", "start_line": 9,
                    "message": "assert 1 == 2"}]))


@respx.mock
async def test_analyze_pr_combines_everything():
    respx.get(f"{R}/pulls/1").mock(return_value=httpx.Response(200, json=_pr()))
    respx.get(f"{R}/pulls/1/files").mock(return_value=httpx.Response(200, json=[
        {"filename": "src/a.py", "status": "modified", "additions": 25, "deletions": 4},
        {"filename": "README.md", "status": "modified", "additions": 5, "deletions": 0}]))
    respx.get(f"{R}/commits/{SHA}/check-runs").mock(return_value=httpx.Response(200, json={
        "check_runs": [{"id": 55, "name": "test", "status": "completed",
                        "conclusion": "failure", "app": {"slug": "github-actions"}}]}))
    respx.get(f"{R}/commits/{SHA}/status").mock(return_value=httpx.Response(200, json={
        "statuses": []}))
    respx.get(f"{R}/pulls/1/reviews").mock(return_value=httpx.Response(200, json=[
        {"user": user("rev"), "state": "CHANGES_REQUESTED"}]))
    respx.post(GQL).mock(return_value=httpx.Response(200, json={"data": {"repository": {
        "pullRequest": {"reviewDecision": "CHANGES_REQUESTED", "mergeStateStatus": "DIRTY",
                        "closingIssuesReferences": {"nodes": [{"number": 7, "title": "bug",
                                                               "state": "OPEN"}]},
                        "reviewThreads": {"nodes": [
                            {"isResolved": False, "path": "src/a.py", "line": 3,
                             "comments": {"nodes": [{"body": "why?"}]}}]}}}}}))
    _mock_failed_job()

    out = await call("analyze_pr", {"repo": "o/r", "number": 1})
    assert out["areas"] == {"src": 29, "(root)": 5}
    assert out["ci"]["state"] == "failure"
    failure = out["ci"]["failures"][0]
    assert failure["failed_steps"] == ["Run tests"]
    assert failure["annotations"][0]["message"] == "assert 1 == 2"
    assert any("exit code 1" in b["text"] for b in failure["error_lines"])
    assert out["linked_issues"][0]["number"] == 7
    att = " | ".join(out["attention"])
    for expected in ("merge conflicts", "failing check", "changes requested by rev",
                     "1 unresolved review thread"):
        assert expected in att


@respx.mock
async def test_analyze_pr_survives_graphql_failure():
    pr = _pr() | {"mergeable": True, "mergeable_state": "clean"}
    respx.get(f"{R}/pulls/1").mock(return_value=httpx.Response(200, json=pr))
    respx.get(f"{R}/pulls/1/files").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{R}/commits/{SHA}/check-runs").mock(return_value=httpx.Response(200, json={
        "check_runs": [{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}]}))
    respx.get(f"{R}/commits/{SHA}/status").mock(return_value=httpx.Response(200, json={}))
    respx.get(f"{R}/pulls/1/reviews").mock(return_value=httpx.Response(200, json=[
        {"user": user("rev"), "state": "APPROVED"}]))
    respx.post(GQL).mock(return_value=httpx.Response(502, json={"message": "bad gateway"}))
    out = await call("analyze_pr", {"repo": "o/r", "number": 1})
    assert out["attention"] == ["nothing blocking: ready to merge"]
    assert out["reviews"]["by_reviewer"] == {"rev": "APPROVED"}


@respx.mock
async def test_analyze_workflow_failure_finds_latest_and_diff_since_green():
    respx.get(f"{R}/actions/runs").mock(return_value=httpx.Response(200, json={
        "workflow_runs": [{"id": 100}]}))
    respx.get(f"{R}/actions/runs/100").mock(return_value=httpx.Response(200, json={
        "id": 100, "name": "CI", "workflow_id": 9, "head_branch": "main", "head_sha": "bad",
        "conclusion": "failure", "status": "completed", "created_at": "2026-12-02T00:00:00Z"}))
    respx.get(f"{R}/actions/runs/100/jobs").mock(return_value=httpx.Response(200, json={
        "jobs": [{"id": 55, "name": "test", "conclusion": "failure",
                  "steps": [{"name": "Run tests", "conclusion": "failure"}]},
                 {"id": 56, "name": "lint", "conclusion": "success"}]}))
    _mock_failed_job()
    prev = respx.get(f"{R}/actions/workflows/9/runs").mock(return_value=httpx.Response(
        200, json={"workflow_runs": [{"id": 90, "head_sha": "good", "conclusion": "success"}]}))
    respx.get(f"{R}/compare/good...bad").mock(return_value=httpx.Response(200, json={
        "total_commits": 1, "commits": [{"sha": "b" * 40, "commit": {"message": "break it"}}],
        "files": [{"filename": "src/x.py"}]}))

    out = await call("analyze_workflow_failure", {"repo": "o/r"})
    assert out["jobs_failed"] == ["test"]
    assert out["failures"][0]["annotations"][0]["path"] == "tests/test_x.py"
    assert out["last_success"]["id"] == 90
    assert out["changes_since_success"]["files"] == ["src/x.py"]
    params = prev.calls[0].request.url.params
    assert params["status"] == "success" and params["branch"] == "main"
    assert params["created"] == "<2026-12-02T00:00:00Z"


@respx.mock
async def test_analyze_workflow_failure_none_found():
    respx.get(f"{R}/actions/runs").mock(return_value=httpx.Response(200, json={
        "workflow_runs": []}))
    assert "No failed runs" in await call_error("analyze_workflow_failure", {"repo": "o/r"})


@respx.mock
async def test_list_failing_workflows_latest_per_workflow():
    respx.get(R).mock(return_value=httpx.Response(200, json={"default_branch": "main"}))
    respx.get(f"{R}/actions/runs").mock(return_value=httpx.Response(200, json={
        "workflow_runs": [
            {"id": 3, "workflow_id": 1, "name": "CI", "conclusion": "failure", "event": "push"},
            {"id": 2, "workflow_id": 1, "name": "CI", "conclusion": "success", "event": "push"},
            {"id": 4, "workflow_id": 2, "name": "Docs", "conclusion": "success",
             "event": "push"},
            {"id": 1, "workflow_id": 3, "name": "Nightly", "conclusion": "success",
             "event": "schedule"}]}))
    out = await call("list_failing_workflows", {"repo": "o/r"})
    f = out["failing"][0]
    assert f["workflows_checked"] == 3 and [x["id"] for x in f["failing"]] == [3]


@respx.mock
async def test_repo_health_flags():
    respx.get(R).mock(return_value=httpx.Response(200, json={
        "full_name": "o/r", "default_branch": "main", "archived": False}))
    respx.get(f"{API}/search/issues").mock(return_value=httpx.Response(200, json={
        "total_count": 3, "items": [{"number": 1, "title": "old"}]}))
    respx.get(f"{R}/actions/runs").mock(return_value=httpx.Response(200, json={
        "workflow_runs": [{"conclusion": "failure", "name": "CI"}]
        + [{"conclusion": "success"}] * 3}))
    respx.get(f"{R}/releases/latest").mock(return_value=httpx.Response(404, json={}))
    respx.get(f"{R}/community/profile").mock(return_value=httpx.Response(200, json={
        "health_percentage": 70, "files": {"readme": {"url": "x"}, "contributing": None}}))
    respx.get(f"{R}/dependabot/alerts").mock(return_value=httpx.Response(200, json=[
        {"security_vulnerability": {"severity": "critical"}}]))
    respx.get(f"{R}/code-scanning/alerts").mock(return_value=httpx.Response(403, json={
        "message": "Advanced Security must be enabled"}))
    respx.get(f"{R}/secret-scanning/alerts").mock(return_value=httpx.Response(200, json=[]))

    out = await call("repo_health", {"repo": "o/r"})
    assert out["ci"]["pass_rate_pct"] == 75
    assert out["community"]["missing"] == ["contributing"]
    assert out.get("latest_release") is None  # compact() drops nulls
    assert out["security"]["dependabot_open"] == 1
    assert "unavailable" in out["security"]["code_scanning_open"]
    flags = " | ".join(out["flags"])
    assert "pass rate on main is 75%" in flags and "latest default-branch run failed" in flags
    assert "1 critical" in flags and "untouched for 30+ days" in flags


@respx.mock
async def test_release_readiness_groups_and_suggests_version():
    respx.get(R).mock(return_value=httpx.Response(200, json={"default_branch": "main"}))
    respx.get(f"{R}/releases/latest").mock(return_value=httpx.Response(200, json={
        "tag_name": "v1.4.2", "published_at": "2026-11-01T00:00:00Z"}))
    respx.get(f"{R}/compare/v1.4.2...main").mock(return_value=httpx.Response(200, json={
        "ahead_by": 3, "total_commits": 3, "files": [{}, {}]}))
    respx.get(f"{R}/commits/main/check-runs").mock(return_value=httpx.Response(200, json={
        "check_runs": [{"id": 1, "name": "ci", "status": "completed",
                        "conclusion": "success"}]}))
    respx.get(f"{R}/commits/main/status").mock(return_value=httpx.Response(200, json={}))
    respx.get(f"{R}/pulls").mock(return_value=httpx.Response(200, json=[]))
    search = respx.get(f"{API}/search/issues").mock(return_value=httpx.Response(200, json={
        "items": [{"number": 1, "title": "feat: add x", "labels": []},
                  {"number": 2, "title": "fix: y", "labels": []},
                  {"number": 3, "title": "Bump deps", "labels": [{"name": "dependencies"}]}]}))
    notes = respx.post(f"{R}/releases/generate-notes").mock(return_value=httpx.Response(
        200, json={"body": "## What's changed"}))

    out = await call("release_readiness", {"repo": "o/r"})
    assert out["suggested_bump"] == "minor" and out["suggested_tag"] == "v1.5.0"
    assert set(out["by_kind"]) == {"feature", "fix", "maintenance"}
    assert out["blockers"] == ["none"] and out["draft_notes"] == "## What's changed"
    assert "merged:>2026-11-01T00:00:00Z" in search.calls[0].request.url.params["q"]
    assert json.loads(notes.calls[0].request.content)["previous_tag_name"] == "v1.4.2"


def test_change_kinds():
    assert _kind("feat!: drop py2", []) == "breaking"
    assert _kind("Add thing", ["enhancement"]) == "feature"
    assert _kind("fix(api): crash", []) == "fix"
    assert _kind("chore: tidy", []) == "maintenance"
    assert _kind("Something", []) == "other"


@respx.mock
async def test_my_work():
    respx.get(f"{API}/user").mock(return_value=httpx.Response(200, json={"login": "me"}))
    pr = {"number": 4, "title": "t", "url": "u", "repository": {"nameWithOwner": "o/r"},
          "author": {"login": "me"}}
    gql = respx.post(GQL).mock(return_value=httpx.Response(200, json={"data": {
        "review": {"issueCount": 1, "nodes": [pr | {"number": 3, "author": {"login": "x"}}]},
        "mine": {"issueCount": 1, "nodes": [pr | {
            "reviewDecision": "APPROVED", "mergeable": "MERGEABLE",
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE"}}}]}}]},
        "assigned": {"issueCount": 0, "nodes": []}}}))
    respx.get(f"{API}/notifications").mock(return_value=httpx.Response(200, json=[
        {"reason": "mention"}, {"reason": "mention"}]))
    out = await call("my_work", {"org": "acme"})
    assert out["my_open_prs"]["failing_ci"] == ["o/r#4"]
    assert out["my_open_prs"]["approved"] == ["o/r#4"]
    assert out["unread_notifications"]["by_reason"] == {"mention": 2}
    v = json.loads(gql.calls[0].request.content)["variables"]
    assert v["rq"] == "is:pr is:open archived:false review-requested:me org:acme"


@pytest.mark.parametrize(("path", "owners"), [
    ("src/api/handler.go", ["@backend"]),
    ("docs/guide.md", ["@docs"]),
    ("web/app.js", ["@frontend"]),
    ("web/README.md", ["@docs"]),
    ("Makefile", ["@lead"]),
])
def test_codeowners_last_match_wins(path, owners):
    text = """# comment
* @lead
*.md @docs
/src/ @backend
web/ @frontend
web/*.md @docs
"""
    assert codeowners_for(text, path)["owners"] == owners


@respx.mock
async def test_find_code_owners():
    respx.get(f"{R}/contents/.github/CODEOWNERS").mock(return_value=httpx.Response(404, json={}))
    respx.get(f"{R}/contents/CODEOWNERS").mock(return_value=httpx.Response(
        200, text="/src/ @o/backend\n"))
    respx.get(f"{R}/contents/docs/CODEOWNERS").mock(return_value=httpx.Response(404, json={}))
    respx.get(f"{R}/commits").mock(return_value=httpx.Response(200, json=[
        {"sha": "a" * 40, "author": user("ann"), "commit": {"message": "x"}},
        {"sha": "b" * 40, "author": user("ann"), "commit": {"message": "y"}},
        {"sha": "c" * 40, "author": user("bob"), "commit": {"message": "z"}}]))
    out = await call("find_code_owners", {"repo": "o/r", "path": "src/main.py"})
    assert out["codeowners_file"] == "CODEOWNERS"
    assert out["match"]["owners"] == ["@o/backend"]
    assert out["recent_committers"][0] == {"login": "ann", "commits": 2}


@respx.mock
async def test_summarize_activity():
    respx.get(f"{API}/search/issues").mock(return_value=httpx.Response(200, json={
        "total_count": 2, "items": [{"number": 1, "title": "t", "state": "open",
                                     "user": user("a")}]}))
    respx.get(f"{R}/releases").mock(return_value=httpx.Response(200, json=[
        {"tag_name": "v9", "published_at": "2999-01-01T00:00:00Z"},
        {"tag_name": "v1", "published_at": "2000-01-01T00:00:00Z"}]))
    respx.get(f"{R}/commits").mock(return_value=httpx.Response(200, json=[
        {"sha": "a" * 40, "author": user("a"), "commit": {"message": "m"}}]))
    out = await call("summarize_activity", {"repo": "o/r", "days": 7})
    assert out["merged_prs"]["total"] == 2
    assert [r["tag_name"] for r in out["releases"]] == ["v9"]
    assert out["top_contributors"] == [{"login": "a", "commits": 1}]
