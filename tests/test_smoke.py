"""Smoke tests: every tool not covered in detail elsewhere runs against a minimal realistic mock
without crashing. Each case: tool, arguments, [(method, url, response json/text, status)]."""

import httpx
import pytest
import respx
from mcp import Client

from tests.conftest import API, GQL, call, server, user

R = f"{API}/repos/o/r"
SHA = "a" * 40
G = "gql"  # marker: GraphQL POST


def gql(data: dict) -> dict:
    return {"data": data}


OWNER_ORG = gql({"repositoryOwner": {"__typename": "Organization"}})
PROJECT = gql({"organization": {"projectV2": {"id": "P1", "title": "B", "fields": {"nodes": [
    {"id": "F1", "name": "Status", "dataType": "SINGLE_SELECT",
     "options": [{"id": "O1", "name": "Todo"}]}]}}}})
CATS = gql({"repository": {"id": "R1", "discussionCategories": {"nodes": [
    {"id": "C1", "name": "Ideas", "slug": "ideas", "isAnswerable": False}]}}})

CASES = [
    ("get_rate_limit", {}, [("GET", f"{API}/rate_limit", {"resources": {"core": {
        "limit": 5000, "remaining": 1}}})]),
    ("get_user", {"username": "jane"}, [("GET", f"{API}/users/jane", user("jane"))]),
    ("search_users", {"query": "jane"}, [("GET", f"{API}/search/users", {"items": [user("j")]})]),
    ("search_repos", {"query": "mcp", "sort": "stars"}, [
        ("GET", f"{API}/search/repositories",
         {"total_count": 1, "items": [{"full_name": "a/b"}]})]),
    ("list_contributors", {"repo": "o/r"}, [("GET", f"{R}/contributors", [user("a")])]),
    ("list_collaborators", {"repo": "o/r"}, [("GET", f"{R}/collaborators", [user("a")])]),
    ("list_forks", {"repo": "o/r"}, [("GET", f"{R}/forks", [{"full_name": "x/r"}])]),
    ("get_repo_traffic", {"repo": "o/r"}, [
        ("GET", f"{R}/traffic/views", {"count": 1, "uniques": 1}),
        ("GET", f"{R}/traffic/clones", {"count": 1, "uniques": 1}),
        ("GET", f"{R}/traffic/popular/referrers", [{"referrer": "google", "count": 1}]),
        ("GET", f"{R}/traffic/popular/paths", [{"path": "/", "count": 1}])]),
    ("list_webhooks", {"repo": "o/r"}, [("GET", f"{R}/hooks", [{"id": 1, "events": ["push"],
                                                                "config": {"url": "https://h"}}])]),
    ("list_starred", {}, [("GET", f"{API}/user/starred", [{"full_name": "a/b"}])]),
    ("create_repo", {"name": "new"}, [("GET", f"{API}/user", user("me")),
                                      ("POST", f"{API}/user/repos", {"full_name": "me/new"})]),
    ("fork_repo", {"repo": "o/r"}, [("POST", f"{R}/forks", {"full_name": "me/r"})]),
    ("archive_repo", {"repo": "o/r"}, [("PATCH", R, {"full_name": "o/r", "archived": True})]),
    ("star_repo", {"repo": "o/r"}, [("PUT", f"{API}/user/starred/o/r", None)]),
    ("watch_repo", {"repo": "o/r", "mode": "ignore"}, [("PUT", f"{R}/subscription", {})]),
    ("list_branches", {"repo": "o/r"}, [("GET", f"{R}/branches", [
        {"name": "main", "commit": {"sha": SHA}, "protected": True}])]),
    ("get_branch", {"repo": "o/r", "branch": "main"}, [
        ("GET", f"{R}/branches/main", {"name": "main", "protected": True, "commit": {
            "sha": SHA, "commit": {"message": "m", "author": {"date": "d"}}}}),
        ("GET", f"{R}/branches/main/protection", {
            "required_pull_request_reviews": {"required_approving_review_count": 2},
            "required_status_checks": {"contexts": ["ci"], "strict": True}})]),
    ("list_tags", {"repo": "o/r"}, [
        ("GET", f"{R}/tags", [{"name": "v1", "commit": {"sha": SHA}}])]),
    ("rename_branch", {"repo": "o/r", "branch": "a", "new_name": "b"}, [
        ("POST", f"{R}/branches/a/rename", {"name": "b"})]),
    ("create_tag", {"repo": "o/r", "tag": "v2", "ref": "main", "message": "rel"}, [
        ("GET", f"{R}/commits/main", SHA), ("POST", f"{R}/git/tags", {"sha": "t" * 40}),
        ("POST", f"{R}/git/refs", {"ref": "refs/tags/v2"})]),
    ("delete_tag", {"repo": "o/r", "tag": "v1"}, [("DELETE", f"{R}/git/refs/tags/v1", None)]),
    ("list_directory", {"repo": "o/r"}, [("GET", f"{R}/contents/", [
        {"name": "src", "type": "dir"}])]),
    ("get_readme", {"repo": "o/r"}, [("GET", f"{R}/readme", {
        "path": "README.md", "encoding": "base64", "content": "aGk="})]),
    ("get_commit", {"repo": "o/r", "sha": SHA}, [("GET", f"{R}/commits/{SHA}", {
        "sha": SHA, "commit": {"message": "m", "author": {"name": "a", "date": "d"}},
        "files": [{"filename": "f", "patch": "@@ +1 @@"}], "parents": [{"sha": SHA}]})]),
    ("search_commits", {"query": "fix"}, [("GET", f"{API}/search/commits", {"items": [
        {"sha": SHA, "commit": {"message": "fix"}, "repository": {"full_name": "o/r"}}]})]),
    ("get_blame", {"repo": "o/r", "path": "a.py", "ref": "main"}, [(G, GQL, gql({
        "repository": {"object": {"blame": {"ranges": [{
            "startingLine": 1, "endingLine": 3, "age": 1, "commit": {
                "oid": SHA, "committedDate": "d", "messageHeadline": "init",
                "author": {"name": "A", "user": {"login": "a"}}}}]}}}}))]),
    ("delete_file", {"repo": "o/r", "path": "a.txt", "message": "rm"}, [
        ("GET", f"{R}/contents/a.txt", {"sha": "s", "type": "file"}),
        ("DELETE", f"{R}/contents/a.txt", {"commit": {"sha": SHA}})]),
    ("list_issue_comments", {"repo": "o/r", "number": 1}, [
        ("GET", f"{R}/issues/1/comments", [{"id": 1, "body": "x", "user": user("a")}])]),
    ("list_labels", {"repo": "o/r"}, [("GET", f"{R}/labels", [{"name": "bug", "color": "f00"}])]),
    ("list_milestones", {"repo": "o/r"}, [("GET", f"{R}/milestones", [{"number": 1,
                                                                        "title": "v1"}])]),
    ("list_sub_issues", {"repo": "o/r", "number": 1}, [("GET", f"{R}/issues/1/sub_issues", [
        {"number": 2, "title": "child"}])]),
    ("add_issue_comment", {"repo": "o/r", "number": 1, "body": "hi"}, [
        ("POST", f"{R}/issues/1/comments", {"id": 9, "body": "hi"})]),
    ("update_issue_comment", {"repo": "o/r", "comment_id": 9, "body": "x"}, [
        ("PATCH", f"{R}/issues/comments/9", {"id": 9})]),
    ("delete_issue_comment", {"repo": "o/r", "comment_id": 9}, [
        ("DELETE", f"{R}/issues/comments/9", None)]),
    ("add_labels", {"repo": "o/r", "number": 1, "labels": ["bug"]}, [
        ("POST", f"{R}/issues/1/labels", [{"name": "bug"}])]),
    ("remove_label", {"repo": "o/r", "number": 1, "label": "needs triage"}, [
        ("DELETE", f"{R}/issues/1/labels/needs%20triage", [])]),
    ("add_assignees", {"repo": "o/r", "number": 1, "assignees": ["a"]}, [
        ("POST", f"{R}/issues/1/assignees", {"assignees": [user("a")]})]),
    ("create_label", {"repo": "o/r", "name": "p1", "color": "#ff0000"}, [
        ("POST", f"{R}/labels", {"name": "p1"})]),
    ("update_label", {"repo": "o/r", "name": "p1", "new_name": "P1"}, [
        ("PATCH", f"{R}/labels/p1", {"name": "P1"})]),
    ("delete_label", {"repo": "o/r", "name": "p1"}, [("DELETE", f"{R}/labels/p1", None)]),
    ("create_milestone", {"repo": "o/r", "title": "v2"}, [
        ("POST", f"{R}/milestones", {"number": 2})]),
    ("update_milestone", {"repo": "o/r", "number": 2, "state": "closed"}, [
        ("PATCH", f"{R}/milestones/2", {"number": 2})]),
    ("add_sub_issue", {"repo": "o/r", "number": 1, "sub_issue_number": 2}, [
        ("GET", f"{R}/issues/2", {"id": 222}), ("POST", f"{R}/issues/1/sub_issues", {})]),
    ("lock_issue", {"repo": "o/r", "number": 1, "reason": "resolved"}, [
        ("PUT", f"{R}/issues/1/lock", None)]),
    ("add_reaction", {"repo": "o/r", "content": "rocket", "issue_number": 1}, [
        ("POST", f"{R}/issues/1/reactions", {"id": 1})]),
    ("list_pulls", {"repo": "o/r"}, [("GET", f"{R}/pulls", [{"number": 1, "user": user("a"),
                                                             "base": {"ref": "main"},
                                                             "head": {"ref": "f"}}])]),
    ("get_pull", {"repo": "o/r", "number": 1}, [("GET", f"{R}/pulls/1", {
        "number": 1, "head": {"sha": SHA, "repo": {"full_name": "o/r"}}, "base": {"ref": "m"},
        "merged_by": None, "milestone": {"title": "v1"},
        "auto_merge": {"merge_method": "squash"}})]),
    ("list_pull_files", {"repo": "o/r", "number": 1}, [
        ("GET", f"{R}/pulls/1/files", [{"filename": "a"}])]),
    ("list_pull_commits", {"repo": "o/r", "number": 1}, [
        ("GET", f"{R}/pulls/1/commits", [{"sha": SHA, "commit": {"message": "m"}}])]),
    ("get_pull_checks", {"repo": "o/r", "number": 1}, [
        ("GET", f"{R}/pulls/1", {"head": {"sha": SHA}}),
        ("GET", f"{R}/commits/{SHA}/check-runs", {"check_runs": []}),
        ("GET", f"{R}/commits/{SHA}/status", {"statuses": []})]),
    ("update_pull", {"repo": "o/r", "number": 1, "state": "closed"}, [
        ("PATCH", f"{R}/pulls/1", {"number": 1})]),
    ("request_reviewers", {"repo": "o/r", "number": 1, "reviewers": ["a"]}, [
        ("POST", f"{R}/pulls/1/requested_reviewers", {"requested_reviewers": [user("a")]})]),
    ("update_pull_branch", {"repo": "o/r", "number": 1}, [
        ("PUT", f"{R}/pulls/1/update-branch", {"message": "Updating"})]),
    ("set_auto_merge", {"repo": "o/r", "number": 1}, [
        ("GET", f"{R}/pulls/1", {"node_id": "PR"}), (G, GQL, gql({"x": {}}))]),
    ("list_review_comments", {"repo": "o/r", "number": 1}, [
        ("GET", f"{R}/pulls/1/comments", [{"id": 1, "path": "a", "line": 1, "body": "x"}])]),
    ("add_review_comment", {"repo": "o/r", "number": 1, "path": "a.py", "line": 2, "body": "x"}, [
        ("GET", f"{R}/pulls/1", {"head": {"sha": SHA}}),
        ("POST", f"{R}/pulls/1/comments", {"id": 3})]),
    ("reply_to_review_comment", {"repo": "o/r", "number": 1, "comment_id": 3, "body": "ok"}, [
        ("POST", f"{R}/pulls/1/comments/3/replies", {"id": 4})]),
    ("resolve_review_thread", {"thread_id": "T1"}, [(G, GQL, gql({"r": {}}))]),
    ("dismiss_review", {"repo": "o/r", "number": 1, "review_id": 5, "message": "stale"}, [
        ("PUT", f"{R}/pulls/1/reviews/5/dismissals", {"id": 5, "state": "DISMISSED"})]),
    ("list_workflows", {"repo": "o/r"}, [("GET", f"{R}/actions/workflows", {"workflows": [
        {"id": 1, "name": "CI", "path": ".github/workflows/ci.yml", "state": "active"}]})]),
    ("get_workflow_run", {"repo": "o/r", "run_id": 5}, [
        ("GET", f"{R}/actions/runs/5", {"id": 5, "pull_requests": [{"number": 1}]}),
        ("GET", f"{R}/actions/runs/5/jobs", {"jobs": [{"id": 1, "steps": []}]})]),
    ("list_run_jobs", {"repo": "o/r", "run_id": 5}, [
        ("GET", f"{R}/actions/runs/5/jobs", {"jobs": [{"id": 1, "steps": [{"name": "s"}]}]})]),
    ("list_run_artifacts", {"repo": "o/r", "run_id": 5}, [
        ("GET", f"{R}/actions/runs/5/artifacts", {"artifacts": [{"id": 1, "name": "a"}]})]),
    ("list_actions_variables", {"repo": "o/r", "environment": "prod"}, [
        ("GET", f"{R}/environments/prod/variables", {"variables": [{"name": "A",
                                                                     "value": "1"}]})]),
    ("list_actions_caches", {"repo": "o/r"}, [
        ("GET", f"{R}/actions/cache/usage", {"active_caches_count": 1}),
        ("GET", f"{R}/actions/caches", {"actions_caches": [{"id": 1, "key": "k"}]})]),
    ("list_runners", {"org": "acme"}, [("GET", f"{API}/orgs/acme/actions/runners", {
        "runners": [{"id": 1, "status": "online", "labels": [{"name": "linux"}]}]})]),
    ("wait_for_workflow_run", {"repo": "o/r", "run_id": 5}, [
        ("GET", f"{R}/actions/runs/5", {"id": 5, "status": "completed"})]),
    ("rerun_job", {"repo": "o/r", "job_id": 5}, [("POST", f"{R}/actions/jobs/5/rerun", None)]),
    ("set_workflow_enabled", {"repo": "o/r", "workflow": "ci.yml", "enabled": False}, [
        ("PUT", f"{R}/actions/workflows/ci.yml/disable", None)]),
    ("cancel_workflow_run", {"repo": "o/r", "run_id": 5}, [
        ("POST", f"{R}/actions/runs/5/cancel", None)]),
    ("delete_workflow_run", {"repo": "o/r", "run_id": 5}, [
        ("DELETE", f"{R}/actions/runs/5", None)]),
    ("delete_actions_cache", {"repo": "o/r", "key": "k"}, [
        ("DELETE", f"{R}/actions/caches", None)]),
    ("list_releases", {"repo": "o/r"}, [("GET", f"{R}/releases", [{"id": 1, "tag_name": "v1",
                                                                   "assets": [{"name": "a"}]}])]),
    ("generate_release_notes", {"repo": "o/r", "tag": "v2"}, [
        ("POST", f"{R}/releases/generate-notes", {"name": "v2", "body": "notes"})]),
    ("update_release", {"repo": "o/r", "release_id": 1, "draft": False}, [
        ("PATCH", f"{R}/releases/1", {"id": 1})]),
    ("delete_release", {"repo": "o/r", "release_id": 1}, [("DELETE", f"{R}/releases/1", None)]),
    ("list_environments", {"repo": "o/r"}, [("GET", f"{R}/environments", {"environments": [{
        "name": "prod", "protection_rules": [
            {"type": "required_reviewers", "reviewers": [{"reviewer": user("boss")}]},
            {"type": "wait_timer", "wait_timer": 5}]}]})]),
    ("list_pending_deployments", {"repo": "o/r", "run_id": 5}, [
        ("GET", f"{R}/actions/runs/5/pending_deployments", [{
            "environment": {"id": 9, "name": "prod"}, "current_user_can_approve": True,
            "reviewers": [{"reviewer": user("boss")}]}])]),
    ("review_pending_deployment", {"repo": "o/r", "run_id": 5, "environment_ids": [9],
                                   "state": "approved"}, [
        ("POST", f"{R}/actions/runs/5/pending_deployments", [{"id": 1, "environment": "prod"}])]),
    ("get_pages_site", {"repo": "o/r"}, [
        ("GET", f"{R}/pages", {"html_url": "https://o.github.io/r", "status": "built"}),
        ("GET", f"{R}/pages/builds/latest", {"status": "built"})]),
    ("list_code_scanning_alerts", {"org": "acme"}, [
        ("GET", f"{API}/orgs/acme/code-scanning/alerts", [{
            "number": 1, "rule": {"id": "py/sql", "security_severity_level": "high"},
            "most_recent_instance": {"location": {"path": "a.py", "start_line": 3}},
            "repository": {"full_name": "acme/x"}}])]),
    ("list_repo_security_advisories", {"repo": "o/r"}, [
        ("GET", f"{R}/security-advisories", [{"ghsa_id": "G"}])]),
    ("get_sbom", {"repo": "o/r"}, [("GET", f"{R}/dependency-graph/sbom", {"sbom": {
        "packages": [{"name": "pkg:pypi/httpx", "versionInfo": "0.27"}]}})]),
    ("dismiss_dependabot_alert", {"repo": "o/r", "number": 1, "reason": "not_used"}, [
        ("PATCH", f"{R}/dependabot/alerts/1", {"number": 1, "state": "dismissed"})]),
    ("dismiss_code_scanning_alert", {"repo": "o/r", "number": 1, "reason": "false positive"}, [
        ("PATCH", f"{R}/code-scanning/alerts/1", {"number": 1, "state": "dismissed"})]),
    ("set_thread_subscription", {"thread_id": "11", "ignored": True}, [
        ("PUT", f"{API}/notifications/threads/11/subscription", {})]),
    ("list_gists", {}, [("GET", f"{API}/gists", [{"id": "g", "files": {"a": {}}}])]),
    ("get_gist", {"gist_id": "g"}, [("GET", f"{API}/gists/g", {"id": "g", "files": {
        "a.py": {"content": "print(1)", "language": "Python"}}})]),
    ("update_gist", {"gist_id": "g", "delete_files": ["old.md"]}, [
        ("PATCH", f"{API}/gists/g", {"id": "g", "files": {}})]),
    ("delete_gist", {"gist_id": "g"}, [("DELETE", f"{API}/gists/g", None)]),
    ("list_my_orgs", {}, [("GET", f"{API}/user/orgs", [{"login": "acme"}])]),
    ("get_org", {"org": "acme"}, [("GET", f"{API}/orgs/acme", {"login": "acme"})]),
    ("list_org_members", {"org": "acme"}, [("GET", f"{API}/orgs/acme/members", [user("a")])]),
    ("list_teams", {"org": "acme"}, [("GET", f"{API}/orgs/acme/teams", [
        {"slug": "core", "parent": {"slug": "eng"}}])]),
    ("list_team_members", {"org": "acme", "team_slug": "core"}, [
        ("GET", f"{API}/orgs/acme/teams/core/members", [user("a")])]),
    ("list_team_repos", {"org": "acme", "team_slug": "core"}, [
        ("GET", f"{API}/orgs/acme/teams/core/repos", [{"full_name": "acme/x",
                                                       "role_name": "admin"}])]),
    ("list_discussion_categories", {"repo": "o/r"}, [(G, GQL, CATS)]),
    ("get_discussion", {"repo": "o/r", "number": 1}, [(G, GQL, gql({"repository": {
        "discussion": {"id": "D1", "number": 1, "title": "t", "body": "b",
                       "comments": {"totalCount": 1, "nodes": [{
                           "id": "C", "body": "c", "author": {"login": "a"},
                           "replies": {"nodes": [{"body": "r"}]}}]}}}}))]),
    ("create_discussion", {"repo": "o/r", "category": "ideas", "title": "t", "body": "b"}, [
        (G, GQL, [CATS, gql({"createDiscussion": {"discussion": {"number": 3,
                                                                 "url": "u"}}})])]),
    ("add_discussion_comment", {"discussion_id": "D1", "body": "x",
                                "reply_to_comment_id": "C"}, [
        (G, GQL, gql({"addDiscussionComment": {"comment": {"id": "C2", "url": "u"}}}))]),
    ("mark_discussion_answer", {"comment_id": "C"}, [(G, GQL, gql({"m": {}}))]),
    ("list_projects", {"owner": "acme"}, [(G, GQL, [OWNER_ORG, gql({"organization": {
        "projectsV2": {"nodes": [{"number": 1, "title": "B", "closed": False, "url": "u",
                                  "updatedAt": "d", "items": {"totalCount": 3}}]}}})])]),
    ("get_project", {"owner": "acme", "number": 1}, [(G, GQL, [OWNER_ORG, PROJECT])]),
    ("list_project_items", {"owner": "acme", "number": 1}, [(G, GQL, [OWNER_ORG, gql({
        "organization": {"projectV2": {"items": {"totalCount": 1, "nodes": [{
            "id": "I1", "type": "ISSUE", "content": {"number": 4, "title": "t",
                                                     "repository": {"nameWithOwner": "o/r"}},
            "fieldValues": {"nodes": [{"name": "Todo", "field": {"name": "Status"}},
                                      {}]}}]}}}})])]),
    ("add_project_item", {"owner": "acme", "number": 1, "repo": "o/r", "issue_number": 4}, [
        ("GET", f"{R}/issues/4", {"node_id": "I_4"}),
        (G, GQL, [OWNER_ORG, PROJECT, gql({"addProjectV2ItemById": {"item": {"id": "I9"}}})])]),
    ("archive_project_item", {"owner": "acme", "number": 1, "item_id": "I9"}, [
        (G, GQL, [OWNER_ORG, PROJECT, gql({"archiveProjectV2Item": {}})])]),
    # admin
    ("list_repo_invitations", {"repo": "o/r"}, [("GET", f"{R}/invitations", [
        {"id": 1, "invitee": user("j"), "permissions": "write"}])]),
    ("cancel_repo_invitation", {"repo": "o/r", "invitation_id": 1}, [
        ("DELETE", f"{R}/invitations/1", None)]),
    ("list_my_repo_invitations", {}, [("GET", f"{API}/user/repository_invitations", [
        {"id": 1, "repository": {"full_name": "a/b"}}])]),
    ("remove_team_repo", {"org": "acme", "team_slug": "t", "repo": "o/r"}, [
        ("DELETE", f"{API}/orgs/acme/teams/t/repos/o/r", None)]),
    ("set_team_membership", {"org": "acme", "team_slug": "t", "username": "j"}, [
        ("PUT", f"{API}/orgs/acme/teams/t/memberships/j", {"state": "active"})]),
    ("remove_team_member", {"org": "acme", "team_slug": "t", "username": "j"}, [
        ("DELETE", f"{API}/orgs/acme/teams/t/memberships/j", None)]),
    ("set_org_membership", {"org": "acme", "username": "j"}, [
        ("PUT", f"{API}/orgs/acme/memberships/j", {"state": "pending", "role": "member"})]),
    ("remove_org_member", {"org": "acme", "username": "j"}, [
        ("DELETE", f"{API}/orgs/acme/members/j", None)]),
    ("delete_webhook", {"repo": "o/r", "hook_id": 4}, [("DELETE", f"{R}/hooks/4", None)]),
    ("ping_webhook", {"org": "acme", "hook_id": 4}, [
        ("POST", f"{API}/orgs/acme/hooks/4/pings", None)]),
    ("redeliver_webhook_delivery", {"repo": "o/r", "hook_id": 4, "delivery_id": 9}, [
        ("POST", f"{R}/hooks/4/deliveries/9/attempts", {})]),
    ("list_deploy_keys", {"repo": "o/r"}, [("GET", f"{R}/keys", [
        {"id": 1, "title": "ci", "read_only": True, "key": "ssh-ed25519 AA"}])]),
    ("delete_deploy_key", {"repo": "o/r", "key_id": 1}, [("DELETE", f"{R}/keys/1", None)]),
    ("list_autolinks", {"repo": "o/r"}, [("GET", f"{R}/autolinks", [
        {"id": 1, "key_prefix": "J-", "url_template": "https://j/<num>"}])]),
    ("create_autolink", {"repo": "o/r", "key_prefix": "J-", "url_template": "https://j/<num>"},
     [("POST", f"{R}/autolinks", {"id": 1, "key_prefix": "J-"})]),
    ("delete_autolink", {"repo": "o/r", "autolink_id": 1}, [
        ("DELETE", f"{R}/autolinks/1", None)]),
    ("delete_environment", {"repo": "o/r", "name": "prod"}, [
        ("DELETE", f"{R}/environments/prod", None)]),
    ("delete_actions_variable", {"repo": "o/r", "name": "V", "environment": "prod"}, [
        ("DELETE", f"{R}/environments/prod/variables/V", None)]),
    ("get_actions_settings", {"repo": "o/r"}, [
        ("GET", f"{R}/actions/permissions", {"enabled": True, "allowed_actions": "all"}),
        ("GET", f"{R}/actions/permissions/workflow", {"default_workflow_permissions": "read"})]),
    ("get_custom_properties", {"repo": "o/r"}, [("GET", f"{R}/properties/values", [
        {"property_name": "team", "value": "pay"}])]),
    ("transfer_repo", {"repo": "o/r", "new_owner": "acme"}, [
        ("POST", f"{R}/transfer", {"full_name": "acme/r"})]),
]


def _resp(payload, status=None):
    if isinstance(payload, str):
        return httpx.Response(status or 200, text=payload)
    if payload is None:
        return httpx.Response(status or 204)
    return httpx.Response(status or 200, json=payload)


@pytest.mark.parametrize(("tool", "args", "mocks"), CASES, ids=[c[0] for c in CASES])
@respx.mock
async def test_tool_runs(tool, args, mocks):
    for method, url, payload in mocks:
        if method == G:
            seq = payload if isinstance(payload, list) else [payload]
            respx.post(url).mock(side_effect=[_resp(p) for p in seq])
        else:
            respx.route(method=method, url=url).mock(return_value=_resp(payload))
    await call(tool, args)


async def test_every_tool_is_tested():
    """Fail when a new tool is added without any test."""
    import pathlib
    import re

    async with Client(server()) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    tested = {c[0] for c in CASES}
    here = pathlib.Path(__file__).parent
    text = "".join(p.read_text(encoding="utf-8") for p in here.glob("test_*.py"))
    tested |= set(re.findall(r'call(?:_error)?\("(\w+)"', text))
    assert names - tested == set()
