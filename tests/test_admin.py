"""Rulesets, administration and the API passthrough: request bodies, guards and encryption."""

import base64
import json

import httpx
import pytest
import respx
from nacl import public

from tests.conftest import API, GQL, call, call_error, tool_names

R = f"{API}/repos/o/r"


def body(route, i: int = -1) -> dict:
    return json.loads(route.calls[i].request.content)


# ---- rulesets -----------------------------------------------------------------------------------

@respx.mock
async def test_create_ruleset_builds_rules_conditions_and_bypass():
    route = respx.post(f"{R}/rulesets").mock(return_value=httpx.Response(201, json={
        "id": 7, "name": "main", "target": "branch", "enforcement": "active",
        "rules": [{"type": "deletion"}],
        "_links": {"html": {"href": "https://github.com/o/r/rules/7"}}}))
    out = await call("create_ruleset", {
        "repo": "o/r", "name": "main", "require_pull_request": True, "required_approvals": 2,
        "required_status_checks": ["test (3.12)"], "require_signed_commits": True})
    sent = body(route)
    assert sent["conditions"] == {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}
    types = [r["type"] for r in sent["rules"]]
    assert types == ["deletion", "non_fast_forward", "required_signatures", "pull_request",
                     "required_status_checks"]
    pr = sent["rules"][3]["parameters"]
    assert pr["required_approving_review_count"] == 2
    assert set(pr) >= {"dismiss_stale_reviews_on_push", "require_code_owner_review",
                       "require_last_push_approval", "required_review_thread_resolution"}
    assert sent["rules"][4]["parameters"]["required_status_checks"] == [
        {"context": "test (3.12)"}]
    assert sent["bypass_actors"] == [
        {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}]
    assert out["id"] == 7 and out["html_url"].endswith("/rules/7")


@respx.mock
async def test_org_ruleset_targets_repositories_and_org_admins():
    route = respx.post(f"{API}/orgs/acme/rulesets").mock(
        return_value=httpx.Response(201, json={"id": 1}))
    await call("create_ruleset", {"org": "acme", "name": "all", "repositories": ["api-*"],
                                  "admins_can_bypass": True})
    sent = body(route)
    assert sent["conditions"]["repository_name"] == {"include": ["api-*"], "exclude": []}
    assert sent["bypass_actors"][0]["actor_type"] == "OrganizationAdmin"


async def test_ruleset_guards():
    assert "exactly one" in await call_error("list_rulesets", {})
    assert "exactly one" in await call_error("list_rulesets", {"repo": "o/r", "org": "o"})
    assert "at least one rule" in await call_error("create_ruleset", {
        "repo": "o/r", "name": "x", "block_force_push": False, "block_deletion": False})
    assert "org-level" in await call_error("create_ruleset", {
        "repo": "o/r", "name": "x", "target": "push"})
    msg = await call_error("create_ruleset", {"org": "o", "name": "x"}, allowed_repos="o/r")
    assert "GITHUB_ALLOWED_REPOS" in msg


@respx.mock
async def test_update_ruleset_merges_conditions_and_sends_only_changes():
    respx.get(f"{R}/rulesets/7").mock(return_value=httpx.Response(200, json={
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}}))
    route = respx.put(f"{R}/rulesets/7").mock(return_value=httpx.Response(200, json={"id": 7}))
    await call("update_ruleset", {"repo": "o/r", "ruleset_id": 7, "enforcement": "evaluate",
                                  "include": ["~DEFAULT_BRANCH", "refs/heads/release/*"]})
    assert body(route) == {"enforcement": "evaluate", "conditions": {"ref_name": {
        "include": ["~DEFAULT_BRANCH", "refs/heads/release/*"], "exclude": []}}}
    assert "Nothing to update" in await call_error("update_ruleset",
                                                   {"repo": "o/r", "ruleset_id": 7})


@respx.mock
async def test_list_get_and_delete_rulesets():
    respx.get(f"{R}/rulesets").mock(return_value=httpx.Response(200, json=[
        {"id": 1, "name": "main", "enforcement": "active", "node_id": "x"}]))
    respx.get(f"{R}/rulesets/1").mock(return_value=httpx.Response(200, json={
        "id": 1, "rules": [{"type": "pull_request", "parameters": {"x": 1}}]}))
    respx.delete(f"{R}/rulesets/1").mock(return_value=httpx.Response(204))
    lst = await call("list_rulesets", {"repo": "o/r"})
    assert lst == [{"id": 1, "name": "main", "enforcement": "active"}]
    assert respx.calls[0].request.url.params["includes_parents"] == "true"
    got = await call("get_ruleset", {"repo": "o/r", "ruleset_id": 1})
    assert got["rules"] == [{"type": "pull_request", "parameters": {"x": 1}}]
    assert "Deleted" in await call("delete_ruleset", {"repo": "o/r", "ruleset_id": 1})


@respx.mock
async def test_branch_rules_and_rule_suites():
    respx.get(f"{R}/rules/branches/feat%2Fx").mock(return_value=httpx.Response(200, json=[
        {"type": "deletion", "ruleset_id": 1, "ruleset_source": "o/r"}]))
    route = respx.get(f"{R}/rulesets/rule-suites").mock(return_value=httpx.Response(
        200, json=[{"id": 9, "actor_name": "bob", "result": "fail", "after_sha": "a" * 40}]))
    rules = await call("get_branch_rules", {"repo": "o/r", "branch": "feat/x"})
    assert rules[0]["source"] == "o/r"
    suites = await call("list_rule_suites", {"repo": "o/r", "result": "fail"})
    assert suites[0]["actor"] == "bob" and len(suites[0]["after_sha"]) == 12
    assert route.calls[0].request.url.params["rule_suite_result"] == "fail"


@respx.mock
async def test_set_and_delete_branch_protection():
    route = respx.put(f"{R}/branches/main/protection").mock(return_value=httpx.Response(
        200, json={"required_pull_request_reviews": {"required_approving_review_count": 2},
                   "enforce_admins": {"enabled": True}}))
    out = await call("set_branch_protection", {"repo": "o/r", "branch": "main",
                                               "required_approvals": 2, "enforce_admins": True,
                                               "required_status_checks": ["ci"]})
    sent = body(route)
    assert sent["required_status_checks"] == {"strict": False, "contexts": ["ci"]}
    assert sent["restrictions"] is None and sent["allow_force_pushes"] is False
    assert out["required_approvals"] == 2 and out["enforce_admins"] is True
    respx.delete(f"{R}/branches/main/protection").mock(return_value=httpx.Response(204))
    assert "Removed" in await call("delete_branch_protection", {"repo": "o/r", "branch": "main"})


# ---- secrets ------------------------------------------------------------------------------------

@respx.mock
async def test_set_secret_encrypts_with_the_repo_public_key(_isolated_env):
    sk = public.PrivateKey.generate()
    pk_b64 = base64.b64encode(bytes(sk.public_key)).decode()
    respx.get(f"{R}/actions/secrets/public-key").mock(
        return_value=httpx.Response(200, json={"key_id": "K1", "key": pk_b64}))
    route = respx.put(f"{R}/actions/secrets/DEPLOY_KEY").mock(return_value=httpx.Response(201))
    out = await call("set_secret", {"repo": "o/r", "name": "DEPLOY_KEY",
                                    "secret_value": "s3cr3t-value"})
    sent = body(route)
    assert sent["key_id"] == "K1" and "s3cr3t" not in json.dumps(sent)
    plain = public.SealedBox(sk).decrypt(base64.b64decode(sent["encrypted_value"]))
    assert plain == b"s3cr3t-value"
    assert "s3cr3t" not in out
    assert "s3cr3t" not in _isolated_env.read_text(encoding="utf-8")  # audit log redacts it


@respx.mock
async def test_secret_paths_for_environment_org_and_dependabot():
    sk = public.PrivateKey.generate()
    key = {"key_id": "K", "key": base64.b64encode(bytes(sk.public_key)).decode()}
    for base in (f"{R}/environments/prod/secrets", f"{API}/orgs/acme/dependabot/secrets"):
        respx.get(f"{base}/public-key").mock(return_value=httpx.Response(200, json=key))
    env = respx.put(f"{R}/environments/prod/secrets/T").mock(return_value=httpx.Response(201))
    org = respx.put(f"{API}/orgs/acme/dependabot/secrets/T").mock(
        return_value=httpx.Response(201))
    await call("set_secret", {"repo": "o/r", "environment": "prod", "name": "T",
                              "secret_value": "v"})
    await call("set_secret", {"org": "acme", "app": "dependabot", "name": "T",
                              "secret_value": "v", "visibility": "all"})
    assert "visibility" not in body(env) and body(org)["visibility"] == "all"
    respx.delete(f"{R}/actions/secrets/T").mock(return_value=httpx.Response(204))
    assert "Deleted" in await call("delete_secret", {"repo": "o/r", "name": "T"})


async def test_secret_name_and_scope_guards():
    assert "Invalid secret name" in await call_error(
        "set_secret", {"repo": "o/r", "name": "GITHUB_X", "secret_value": "v"})
    assert "Invalid secret name" in await call_error(
        "set_secret", {"repo": "o/r", "name": "1BAD", "secret_value": "v"})
    assert "Environment secrets" in await call_error(
        "set_secret", {"org": "o", "environment": "e", "name": "A", "secret_value": "v"})
    assert "GITHUB_ALLOWED_REPOS" in await call_error(
        "set_secret", {"org": "o", "name": "A", "secret_value": "v"}, allowed_repos="o/r")


# ---- collaborators, teams, org ------------------------------------------------------------------

@respx.mock
async def test_collaborators_and_invitations():
    respx.put(f"{R}/collaborators/jane").mock(return_value=httpx.Response(201, json={"id": 3}))
    assert "invitation id 3" in await call("add_collaborator", {"repo": "o/r",
                                                                "username": "jane"})
    respx.put(f"{R}/collaborators/bob").mock(return_value=httpx.Response(204))
    assert "permission to admin" in await call("add_collaborator", {
        "repo": "o/r", "username": "bob", "permission": "admin"})
    respx.get(f"{R}/collaborators/jane/permission").mock(return_value=httpx.Response(
        200, json={"permission": "write", "role_name": "write", "user": {"login": "jane"}}))
    assert (await call("get_collaborator_permission", {"repo": "o/r", "username": "jane"}))[
        "permission"] == "write"
    respx.delete(f"{R}/collaborators/jane").mock(return_value=httpx.Response(204))
    assert "Removed" in await call("remove_collaborator", {"repo": "o/r", "username": "jane"})
    respx.patch(f"{API}/user/repository_invitations/5").mock(return_value=httpx.Response(204))
    respx.delete(f"{API}/user/repository_invitations/6").mock(return_value=httpx.Response(204))
    assert "Accepted" in await call("respond_to_repo_invitation", {"invitation_id": 5})
    assert "Declined" in await call("respond_to_repo_invitation", {"invitation_id": 6,
                                                                   "accept": False})


@respx.mock
async def test_create_team_resolves_parent_and_team_repo_permission():
    respx.get(f"{API}/orgs/acme/teams/eng").mock(return_value=httpx.Response(
        200, json={"id": 11}))
    route = respx.post(f"{API}/orgs/acme/teams").mock(return_value=httpx.Response(
        201, json={"id": 12, "slug": "api", "name": "API"}))
    out = await call("create_team", {"org": "acme", "name": "API", "parent_team_slug": "eng"})
    assert body(route)["parent_team_id"] == 11 and out["slug"] == "api"
    perm = respx.put(f"{API}/orgs/acme/teams/api/repos/o/r").mock(
        return_value=httpx.Response(204))
    await call("set_team_repo_permission", {"org": "acme", "team_slug": "api", "repo": "o/r",
                                            "permission": "maintain"})
    assert body(perm) == {"permission": "maintain"}
    msg = await call_error("set_team_repo_permission", {
        "org": "acme", "team_slug": "api", "repo": "x/y"}, allowed_repos="o/r")
    assert "not in GITHUB_ALLOWED_REPOS" in msg


async def test_org_wide_writes_are_blocked_by_the_allow_list():
    for tool, args in [("remove_org_member", {"org": "o", "username": "u"}),
                       ("set_org_membership", {"org": "o", "username": "u"}),
                       ("create_webhook", {"org": "o", "url": "https://h"}),
                       ("create_team", {"org": "o", "name": "t"})]:
        assert "GITHUB_ALLOWED_REPOS" in await call_error(tool, args, allowed_repos="o/r")


# ---- webhooks, keys, environments, settings -----------------------------------------------------

@respx.mock
async def test_webhook_create_update_and_deliveries():
    route = respx.post(f"{R}/hooks").mock(return_value=httpx.Response(201, json={
        "id": 4, "active": True, "events": ["push"], "config": {"url": "https://h",
                                                                "secret": "********"}}))
    out = await call("create_webhook", {"repo": "o/r", "url": "https://h", "secret": "shh"})
    assert body(route)["config"]["secret"] == "shh" and "secret" not in json.dumps(out)
    respx.get(f"{R}/hooks/4").mock(return_value=httpx.Response(200, json={
        "config": {"url": "https://h", "content_type": "json"}}))
    upd = respx.patch(f"{R}/hooks/4").mock(return_value=httpx.Response(200, json={"id": 4}))
    await call("update_webhook", {"repo": "o/r", "hook_id": 4, "secret": "new",
                                  "events": ["*"]})
    assert body(upd) == {"events": ["*"], "config": {
        "url": "https://h", "content_type": "json", "insecure_ssl": "0", "secret": "new"}}
    respx.get(f"{R}/hooks/4/deliveries").mock(return_value=httpx.Response(200, json=[
        {"id": 1, "status_code": 200}, {"id": 2, "status_code": 502}]))
    failed = await call("list_webhook_deliveries", {"repo": "o/r", "hook_id": 4,
                                                    "failed_only": True})
    assert [d["id"] for d in failed] == [2]
    assert "http(s)" in await call_error("create_webhook", {"repo": "o/r", "url": "ftp://x"})


@respx.mock
async def test_environment_resolves_user_and_team_reviewers():
    respx.get(f"{API}/users/jane").mock(return_value=httpx.Response(200, json={"id": 1}))
    respx.get(f"{API}/orgs/acme/teams/ops").mock(return_value=httpx.Response(
        200, json={"id": 2}))
    route = respx.put(f"{R}/environments/prod").mock(return_value=httpx.Response(200, json={
        "name": "prod", "protection_rules": [{"type": "required_reviewers"}]}))
    out = await call("create_or_update_environment", {
        "repo": "o/r", "name": "prod", "reviewers": ["jane", "acme/ops"], "wait_minutes": 5,
        "protected_branches_only": True})
    sent = body(route)
    assert sent["reviewers"] == [{"type": "User", "id": 1}, {"type": "Team", "id": 2}]
    assert sent["wait_timer"] == 5
    assert sent["deployment_branch_policy"] == {"protected_branches": True,
                                                "custom_branch_policies": False}
    assert out["protection_rules"] == ["required_reviewers"]


@respx.mock
async def test_security_settings_get_and_set():
    respx.get(R).mock(return_value=httpx.Response(200, json={"security_and_analysis": {
        "secret_scanning": {"status": "enabled"},
        "dependabot_security_updates": {"status": "enabled"}}}))
    respx.get(f"{R}/vulnerability-alerts").mock(return_value=httpx.Response(404, json={}))
    respx.get(f"{R}/automated-security-fixes").mock(
        return_value=httpx.Response(200, json={"enabled": False}))
    respx.get(f"{R}/private-vulnerability-reporting").mock(
        return_value=httpx.Response(200, json={"enabled": True}))
    got = await call("get_security_settings", {"repo": "o/r"})
    assert got == {"dependabot_alerts": False, "dependabot_security_updates": False,
                   "private_vulnerability_reporting": True, "secret_scanning": True}
    alerts = respx.put(f"{R}/vulnerability-alerts").mock(return_value=httpx.Response(204))
    fixes = respx.put(f"{R}/automated-security-fixes").mock(return_value=httpx.Response(204))
    patch = respx.patch(R).mock(return_value=httpx.Response(200, json={}))
    out = await call("set_security_settings", {
        "repo": "o/r", "dependabot_alerts": True, "dependabot_security_updates": True,
        "secret_scanning_push_protection": True})
    assert alerts.called and fixes.called
    assert body(patch) == {"security_and_analysis": {
        "secret_scanning_push_protection": {"status": "enabled"}}}
    assert out["secret_scanning_push_protection"] is True
    assert "Nothing to change" in await call_error("set_security_settings", {"repo": "o/r"})


@respx.mock
async def test_actions_settings_keep_unchanged_values():
    respx.get(f"{R}/actions/permissions").mock(return_value=httpx.Response(
        200, json={"enabled": True, "allowed_actions": "all"}))
    respx.get(f"{R}/actions/permissions/workflow").mock(return_value=httpx.Response(200, json={
        "default_workflow_permissions": "write", "can_approve_pull_request_reviews": True}))
    route = respx.put(f"{R}/actions/permissions/workflow").mock(
        return_value=httpx.Response(204))
    out = await call("set_actions_settings", {"repo": "o/r",
                                              "default_workflow_permissions": "read"})
    assert body(route) == {"default_workflow_permissions": "read",
                           "can_approve_pull_request_reviews": True}
    assert out["enabled"] is True


@respx.mock
async def test_configure_pages_creates_then_sets_domain():
    get = respx.get(f"{R}/pages").mock(side_effect=[
        httpx.Response(404, json={}), httpx.Response(200, json={
            "html_url": "https://o.github.io/r", "build_type": "workflow", "cname": "d.io"})])
    post = respx.post(f"{R}/pages").mock(return_value=httpx.Response(201, json={}))
    put = respx.put(f"{R}/pages").mock(return_value=httpx.Response(204))
    out = await call("configure_pages", {"repo": "o/r", "cname": "d.io"})
    assert body(post) == {"build_type": "workflow"}
    assert body(put) == {"build_type": "workflow", "cname": "d.io"}
    assert get.call_count == 2 and out["cname"] == "d.io"
    assert "needs branch" in await call_error("configure_pages", {"repo": "o/r",
                                                                  "build_type": "legacy"})


@respx.mock
async def test_deploy_keys_autolinks_and_custom_properties():
    route = respx.post(f"{R}/keys").mock(return_value=httpx.Response(201, json={"id": 1}))
    await call("add_deploy_key", {"repo": "o/r", "title": "ci", "public_key": "ssh-ed25519 AA"})
    assert body(route)["read_only"] is True
    assert "never pass a private key" in await call_error("add_deploy_key", {
        "repo": "o/r", "title": "x", "public_key": "-----BEGIN OPENSSH PRIVATE KEY-----"})
    assert "<num>" in await call_error("create_autolink", {
        "repo": "o/r", "key_prefix": "J-", "url_template": "https://j/x"})
    props = respx.patch(f"{R}/properties/values").mock(return_value=httpx.Response(204))
    respx.get(f"{R}/properties/values").mock(return_value=httpx.Response(
        200, json=[{"property_name": "team", "value": "pay"}]))
    out = await call("set_custom_properties", {"repo": "o/r", "properties": {"team": "pay"}})
    assert body(props) == {"properties": [{"property_name": "team", "value": "pay"}]}
    assert out == [{"name": "team", "value": "pay"}]


@respx.mock
async def test_delete_repo_requires_the_exact_name():
    assert "confirm_name must be exactly 'o/r'" in await call_error(
        "delete_repo", {"repo": "o/r", "confirm_name": "r"})
    respx.delete(R).mock(return_value=httpx.Response(204))
    assert "Deleted o/r" in await call("delete_repo", {"repo": "o/r", "confirm_name": "O/R"})


# ---- API passthrough ----------------------------------------------------------------------------

@respx.mock
async def test_api_get_passes_params_and_bounds_lists():
    route = respx.get(f"{API}/orgs/acme/packages").mock(return_value=httpx.Response(
        200, json=[{"id": i} for i in range(80)]))
    out = await call("github_api_get", {"path": "orgs/acme/packages",
                                        "params": {"package_type": "container"}})
    assert route.calls[0].request.url.params["package_type"] == "container"
    assert out["status"] == 200 and len(out["data"]) == 50 and "truncated_items" in out
    respx.get(f"{R}/topics").mock(return_value=httpx.Response(200, json={"names": ["a"]}))
    full = await call("github_api_get", {"path": f"{API}/repos/o/r/topics"})
    assert full["data"] == {"names": ["a"]}


@pytest.mark.parametrize("path,msg", [
    ("https://evil.example/repos/o/r", "Only paths on"),
    ("/repos/o/r/../../user", "Invalid API path"),
    ("/repos/o/r/%2e%2e/x", "Invalid API path"),
    ("//evil.example/x", "Invalid API path"),
    ("/repos/o/r/issues?state=all", "params"),
])
async def test_api_path_validation(path, msg):
    assert msg in await call_error("github_api_get", {"path": path})


async def test_api_respects_the_allow_list():
    kw = {"allowed_repos": "o/r"}
    assert "not in GITHUB_ALLOWED_REPOS" in await call_error(
        "github_api_get", {"path": "/repos/x/y/topics"}, **kw)
    assert "only reaches" in await call_error("github_api_get", {"path": "/search/code"}, **kw)
    assert "only reaches" in await call_error("github_api_request", {
        "method": "DELETE", "path": "/user/starred/x/y"}, **kw)
    assert "Raw GraphQL is disabled" in await call_error(
        "github_graphql", {"query": "{viewer{login}}"}, **kw)


@respx.mock
async def test_api_request_sends_body():
    route = respx.put(f"{R}/topics").mock(return_value=httpx.Response(
        200, json={"names": ["mcp"]}))
    out = await call("github_api_request", {"method": "PUT", "path": "/repos/o/r/topics",
                                            "body": {"names": ["mcp"]}})
    assert body(route) == {"names": ["mcp"]} and out["data"] == {"names": ["mcp"]}


@respx.mock
async def test_graphql_query_vs_mutation():
    respx.post(GQL).mock(return_value=httpx.Response(200, json={"data": {"viewer": {
        "login": "me"}}}))
    out = await call("github_graphql", {"query": "query { viewer { login } }"})
    assert out["data"] == {"viewer": {"login": "me"}}
    # the word "mutation" inside a string or comment is not a mutation
    await call("github_graphql", {"query": '# mutation\n{ search(query: "mutation x") { n } }'})
    assert "Mutations are not allowed" in await call_error(
        "github_graphql", {"query": "mutation { addStar(input:{starrableId:\"1\"}) { x } }"})
    assert "not a mutation" in await call_error("github_graphql_mutation",
                                                {"query": "{ viewer { login } }"})
    await call("github_graphql_mutation", {"query": "mutation{addStar(input:{}){x}}"})


async def test_read_only_mode_hides_admin_writes_and_raw_writes():
    names = await tool_names(read_only=True)
    assert {"list_rulesets", "get_branch_rules", "github_api_get", "github_graphql"} <= names
    assert names.isdisjoint({"create_ruleset", "set_secret", "delete_repo",
                             "github_api_request", "github_graphql_mutation"})


def test_audit_redacts_secret_values_but_not_flags():
    from gh_insights_mcp.audit import redact

    out = redact({"secret_value": "x", "secret": "y", "admins_can_bypass": True,
                  "bypass_actors": [{"actor_id": 5}], "secret_scanning": False,
                  "password": None})
    assert out == {"secret_value": "***", "secret": "***", "admins_can_bypass": True,
                   "bypass_actors": [{"actor_id": 5}], "secret_scanning": False,
                   "password": None}
