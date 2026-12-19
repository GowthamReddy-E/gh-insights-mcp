# Changelog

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
