# Changelog

## 0.2.0 (2026-12-20)

- Setup for macOS, Linux and Windows (PowerShell) with per-OS animated demos; uv install per
  OS, VS Code (`"servers"`) and Windows Cursor config paths
- New `rulesets` group (9 tools): repo and org rulesets (create/update/delete with required PRs,
  status checks, signed commits, linear history, bypass actors), effective rules per branch,
  rule evaluations (blocked pushes), classic branch protection set/delete
- New `admin` group (40 tools): collaborators and invitations, teams and org members, webhooks
  with deliveries and redelivery, deploy keys, autolinks, environments with reviewers, encrypted
  Actions/Dependabot/Codespaces secrets (PyNaCl), security and Actions settings, Pages, custom
  properties, transfer and delete repo
- New `api` group (4 tools): REST and GraphQL passthrough for every other GitHub feature; respects
  read-only mode and `GITHUB_ALLOWED_REPOS`
- New `admin` preset; `security` preset includes `rulesets`. 210 tools in 20 groups
- `get_security_settings` returns true/false for every feature (GitHub's status strings no
  longer override the Dependabot security-updates flag)
- Audit log no longer masks booleans under secret-like names (`admins_can_bypass`,
  `secret_scanning`); secret values are still masked
- Docs: rulesets and webhook-to-Jenkins guides in `docs/USAGE.md`, new example questions,
  troubleshooting rows, review rules for the passthrough and secrets
- Tested live: `scripts/live_admin_check.py` (52 calls, 45 tools, all ok). Not run live: team and
  org-member tools and `transfer_repo` (need an org), `set_custom_properties` (org repos only)

## 0.1.0 (2026-12-20)

First release.

- 157 tools in 17 groups: insights, users, repos, branches, code, issues, pulls, reviews,
  actions, releases, deployments, security, notifications, discussions, projects, orgs, gists
- 8 insight tools: `analyze_pr`, `analyze_workflow_failure`, `list_failing_workflows`,
  `repo_health`, `release_readiness`, `my_work`, `find_code_owners`, `summarize_activity`
- 6 prompts: `review_pr`, `fix_failing_ci`, `triage_issues`, `draft_release_notes`, `standup`,
  `health_report`
- Auth with a PAT or a GitHub App; GitHub Enterprise Server support
- Read-only mode, toolset presets, a repository allow-list, an audit log, ETag + TTL caching,
  rate-limit handling, stdio and streamable-http transports
- Tested live against github.com: 82 of 90 read tools and 64 of 67 write tools
  (`scripts/live_check.py`, `live_write_check.py`, `live_actions_check.py`)
- CI on Linux (Python 3.11-3.13), macOS and Windows
