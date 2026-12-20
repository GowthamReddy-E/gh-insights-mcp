# gh-insights-mcp — Project Plan

Repository: https://github.com/GowthamReddy-E/gh-insights-mcp (default branch `gh-insights-mcp-main`).

An open-source [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server that lets AI
assistants (Claude Code, Claude Desktop, Cursor, ...) work with **GitHub**: browse repos and code,
triage issues, review pull requests, investigate failing Actions runs, and manage releases — with a
**read-only mode** and **toolset filtering** so it is safe and cheap to run.

It follows the same architecture and conventions as the sibling `Jenkins_mcp` project, so the two
servers feel identical to use and maintain.

---

## 1. Goals and non-goals

### Goals
1. **Insight-first tools.** One call answers a real question ("Why is this PR's CI red?", "What's
   blocking this release?") instead of forcing the model to chain 6 raw API calls.
2. **Safe by default.** Every tool is tagged read / write / destructive. `GITHUB_READ_ONLY=true`
   hides everything that changes GitHub. Destructive tools carry MCP annotations so clients confirm.
3. **Small, bounded outputs.** Compact JSON, truncation, pagination limits, GraphQL field
   selection — keep the model's context window lean.
4. **Works with github.com and GitHub Enterprise Server (GHES).** Configurable API base URL.
5. **Well tested.** End-to-end tests through `mcp.Client` with GitHub mocked by `respx`.

### Non-goals (v1)
- Full GitHub API coverage (the official `github/github-mcp-server` already aims for breadth; this
  project aims for **depth and quality** on the workflows developers actually do).
- Admin features: org/enterprise settings, billing, secrets *values*, branch-protection editing,
  repo deletion, force-push. (Deliberately excluded, like the Groovy console in Jenkins MCP.)
- A web UI or hosted service.

### Differentiation vs. the official GitHub MCP server
| Area | This project |
|------|--------------|
| Insight tools | `analyze_pr`, `analyze_workflow_failure`, `repo_health`, `release_readiness` |
| Cross-tool story | Pairs with Jenkins MCP (e.g. link a PR to its Jenkins build) |
| Output size | Aggressive compaction + per-tool limits |
| Language | Python (same stack as Jenkins MCP) |

---

## Status (2026-12-20)

| Phase | State |
|-------|-------|
| 0 Bootstrap | ✅ done |
| 1 Read-only MVP | ✅ done (105 read tools, 8 insight tools) |
| 2 Write workflows | ✅ done (105 write/destructive tools, 6 prompts) |
| 3 Enterprise & auth | ✅ done: GHES, GitHub App auth, allow-list, security tools, ETag cache. Remaining: GHES live test |
| 4 Polish & distribution | 🟡 partial: streamable-http transport, release workflow, demos (macOS/Linux/Windows). Remaining: PyPI, Docker, MCP registry, resources, HTTP auth, Jenkins bridge |
| 5 Administration | ✅ done: rulesets, branch protection, access, webhooks, deploy keys, environments, secrets, settings, Pages, API passthrough (live-tested: 52 calls ok) |

Built: 210 tools in 20 groups (insights, users, repos, branches, code, issues, pulls, reviews,
actions, releases, deployments, security, notifications, discussions, projects, orgs, gists,
rulesets, admin, api), 278 tests, every tool covered. Python package `gh_insights_mcp`, command `gh-insights-mcp`.
Scope grew beyond the first plan (§5) to cover Discussions, Projects v2, deployments and
environments, gists, orgs and teams, caches and runners, rulesets and administration, and a
REST/GraphQL passthrough for everything else.

Live-tested on github.com: read, write, Actions and admin checks (`scripts/live_*_check.py`).
Next: release v0.2.0; auth for the streamable-http transport; live test of team/org tools (needs
an org) and a GHES instance; publish to PyPI; Jenkins bridge (webhooks to Jenkins work today when
GitHub can reach it, see docs/USAGE.md).

## 2. Tech stack

| Concern | Choice |
|---------|--------|
| Language | Python 3.11+ |
| MCP | MCP Python SDK v2 (`MCPServer`), stdio transport first, Streamable HTTP later |
| HTTP | `httpx` (async), `truststore` for corporate CAs |
| Config | `pydantic-settings` (`GITHUB_*` env vars or `.env`) |
| APIs | REST v3 for most calls; GraphQL v4 where it saves round trips (PR review threads, project boards) |
| Auth | Fine-grained PAT (default), classic PAT, GitHub App (installation token) — phase 3 |
| Tests | `pytest`, `pytest-asyncio`, `respx` |
| Lint/format | `ruff` (line length 100) |
| Packaging | `hatchling`, console script `gh-insights-mcp` |
| CI | GitHub Actions: lint + tests on 3.10–3.13, release to PyPI on tag |

---

## 3. Repository layout

```
GitHub/
├── .github/
│   ├── workflows/ci.yml            # ruff + pytest matrix
│   ├── workflows/release.yml       # build + publish on v* tag
│   ├── ISSUE_TEMPLATE/{bug,feature}.yml
│   └── pull_request_template.md
├── docs/
│   ├── tools.md                    # generated/maintained tool reference
│   ├── auth.md                     # PAT scopes, GitHub App setup, GHES
│   └── demo/
├── src/gh_insights_mcp/
│   ├── __init__.py
│   ├── __main__.py                 # entry point: load settings, run server
│   ├── config.py                   # Settings (pydantic-settings)
│   ├── client.py                   # GitHubClient, GitHubError, rate-limit + pagination helpers
│   ├── graphql.py                  # small GraphQL helper + query strings
│   ├── server.py                   # create_server(settings)
│   ├── prompts.py                  # MCP prompts
│   └── tools/
│       ├── __init__.py             # Registrar, groups, presets, toolset filtering
│       ├── _common.py              # compact(), truncate(), gather_limited(), parse_repo()
│       ├── insights.py             # one-call analysis tools
│       ├── repos.py
│       ├── code.py                 # contents, search, commits, branches, compare
│       ├── issues.py
│       ├── pulls.py
│       ├── reviews.py
│       ├── actions.py              # workflows, runs, jobs, logs, artifacts
│       ├── releases.py
│       ├── notifications.py
│       ├── security.py             # code scanning, Dependabot, secret-scanning alerts (read-only)
│       └── users.py                # whoami, orgs, teams
├── tests/
│   ├── conftest.py                 # settings fixture, respx router, mcp.Client fixture
│   ├── test_config.py
│   ├── test_client.py              # auth headers, pagination, rate limits, errors
│   ├── test_tools.py               # end-to-end per tool
│   └── test_efficiency.py          # output-size / request-count budgets
├── .env.example                    # placeholders only
├── .gitignore
├── CLAUDE.md
├── CONTRIBUTING.md
├── LICENSE                         # MIT
├── README.md
└── pyproject.toml
```

---

## 4. Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `GITHUB_TOKEN` | — (required) | PAT or App installation token |
| `GITHUB_API_URL` | `https://api.github.com` | Set to `https://ghe.example.com/api/v3` for GHES |
| `GITHUB_GRAPHQL_URL` | derived from API URL | Override for unusual GHES setups |
| `GITHUB_READ_ONLY` | `false` | Hide all ✏️ / 🛑 tools |
| `GITHUB_TOOLSETS` | `all` | Presets or groups, comma-separated (see below) |
| `GITHUB_DEFAULT_OWNER` | — | Lets the model say `my-repo` instead of `owner/my-repo` |
| `GITHUB_ALLOWED_REPOS` | — | Optional allow-list (`org/*`, `org/repo`) — refuse anything else |
| `GITHUB_TIMEOUT` | `30` | Request timeout (s) |
| `GITHUB_MAX_CONCURRENCY` | `8` | Cap for `gather_limited` |
| `GITHUB_CACHE_TTL` | `30` | Read cache TTL (s); any write clears it |
| `GITHUB_VERIFY_SSL` / `GITHUB_CA_BUNDLE` | `true` / — | TLS for GHES |
| `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY(_PATH)`, `GITHUB_APP_INSTALLATION_ID` | — | GitHub App auth |
| `GITHUB_AUDIT_LOG` | `~/.gh-insights-mcp/audit.jsonl` | Audit log of every write |

**Toolset presets**
- `dev` — insights, repos, code, pulls, reviews, actions
- `triage` — insights, issues, pulls, actions, notifications
- `release` — insights, repos, code, releases, actions
- `security` — security, repos
- `all`

---

## 5. Tool catalogue (target v1.0)

✏️ = writes to GitHub, 🛑 = destructive (requires client confirmation; hidden in read-only mode).

### Insights (start here)
| Tool | What it answers |
|------|-----------------|
| `analyze_pr` | "Summarise this PR": description, size, files by area, CI status per check, failing job with error lines, review state, unresolved threads, mergeability, linked issues |
| `analyze_workflow_failure` | "Why did this Actions run fail?": failed jobs → failed steps → log excerpt around the error, annotations, commit, diff vs. last green run |
| `list_failing_workflows` | "What's red?" across a repo or org's default branches |
| `repo_health` | Open PRs/issues age, stale PRs, CI pass rate (last N runs), open security alerts, last release |
| `release_readiness` | Commits/PRs since last tag, unmerged PRs targeting milestone, CI status of `main`, draft release notes |
| `my_work` | "What needs my attention?": review requests, assigned issues, mentions, my PRs with failing CI |

### Repos
`get_repo`, `list_repos` (user/org), `search_repos`, `list_branches`, `get_branch`,
`list_tags`, `list_contributors`, `create_branch` ✏️, `fork_repo` ✏️

### Code
`get_file_contents` (with line range + size cap), `list_directory`, `search_code`,
`list_commits`, `get_commit` (diff truncated), `compare_refs`, `blame_file` (GraphQL),
`create_or_update_file` ✏️, `push_files` ✏️ (multi-file commit via Git Data API)

### Issues
`list_issues`, `search_issues`, `get_issue` (with comments, timeline summary),
`create_issue` ✏️, `update_issue` ✏️ (title/body/labels/assignees/milestone/state),
`add_issue_comment` ✏️, `list_labels`, `list_milestones`

### Pull requests
`list_pulls`, `search_pulls`, `get_pull`, `get_pull_diff` (truncated, per-file filter),
`list_pull_files`, `get_pull_checks`, `create_pull` ✏️, `update_pull` ✏️,
`update_pull_branch` ✏️, `request_reviewers` ✏️, `merge_pull` 🛑

### Reviews
`list_reviews`, `list_review_threads` (GraphQL, with resolved state), `create_review` ✏️
(with inline comments), `reply_to_review_thread` ✏️, `resolve_review_thread` ✏️

### Actions
`list_workflows`, `list_workflow_runs` (filters: branch, status, event, actor),
`get_workflow_run`, `list_run_jobs`, `get_job_log` (tail / grep / around-error),
`list_run_artifacts`, `get_artifact` (metadata + small text artifacts),
`rerun_workflow` ✏️ (all / failed jobs), `dispatch_workflow` ✏️, `cancel_workflow_run` 🛑,
`wait_for_workflow_run` (polls with progress notifications)

### Releases
`list_releases`, `get_release`, `get_latest_release`, `generate_release_notes`,
`create_release` ✏️ (draft by default), `update_release` ✏️, `delete_release` 🛑

### Notifications
`list_notifications`, `mark_notification_read` ✏️

### Security (read-only)
`list_code_scanning_alerts`, `list_dependabot_alerts`, `list_secret_scanning_alerts`
(never returns secret values)

### Users / system
`whoami` (login, token scopes, rate-limit remaining), `list_orgs`, `list_team_members`,
`get_rate_limit`

### Prompts
- `review_pr` — structured code review of a PR using `analyze_pr` + `get_pull_diff`
- `triage_issues` — label/prioritise new issues in a repo
- `fix_failing_ci` — `analyze_workflow_failure` → locate code → propose patch
- `draft_release_notes` — from `release_readiness`

### Resources (phase 4)
`github://{owner}/{repo}/README`, `github://{owner}/{repo}/file/{path}@{ref}`

---

## 6. Core design rules

1. **Decorator by effect:** `@t.read`, `@t.write`, `@t.destructive`. Read-only mode and MCP
   annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`) are derived from it.
2. **Errors:** raise `GitHubError` with a human-readable message (status, GitHub's `message`,
   docs URL, missing scope hint from `X-Accepted-OAuth-Scopes`). Never leak the token.
3. **Rate limits:** read `X-RateLimit-*`; on 403/429 secondary limit honour `Retry-After` with a
   capped backoff; surface remaining quota in `whoami`.
4. **Pagination:** follow `Link` headers up to a per-tool `limit` (default 30, hard max 100–300);
   always report `truncated: true` when more exist.
5. **Bounded output:** `compact()` strips `null`, `*_url` noise, and nested `user` objects down to
   `login`; diffs and logs are truncated with a clear marker.
6. **Fan-out:** `gather_limited()` for parallel calls; never loop one request per item serially.
   Prefer one GraphQL query when it replaces N REST calls.
7. **Caching:** only reads, short TTL, keyed by URL + params; any write clears it. Use ETags
   (`If-None-Match`) — 304s don't cost rate limit.
8. **Input validation:** `owner/repo`, refs, and paths are validated before going into URLs;
   enforce `GITHUB_ALLOWED_REPOS` in one place (`parse_repo()`).
9. **Secrets:** `.env.example` has placeholders only; never commit `.env`; logs go to stderr and
   redact `Authorization`.

---

## 7. Roadmap and milestones

### Phase 0 — Bootstrap (≈2 days)
- [ ] `git init`, MIT license, `.gitignore`, `pyproject.toml`, `ruff`, `pytest` config
- [ ] `config.py`, `client.py` (auth header, base URL, errors, pagination, rate-limit handling)
- [ ] `server.py` + `Registrar` with read/write/destructive + toolset filtering
- [ ] `whoami` tool end-to-end with a test
- [ ] CI workflow (lint + test matrix), `CLAUDE.md`, `CONTRIBUTING.md`, PR/issue templates
- **Exit:** `claude mcp add github -- .venv/bin/gh-insights-mcp` connects and `whoami` works.

### Phase 1 — Read-only MVP, v0.1.0 (≈1–1.5 weeks)
- [ ] Repos, Code, Issues, Pulls (read tools)
- [ ] Actions read tools incl. `get_job_log` with tail/grep
- [ ] Insights: `analyze_pr`, `analyze_workflow_failure`, `my_work`
- [ ] Read-only mode verified by test (no ✏️/🛑 tools listed)
- [ ] README with quick start, tool tables, example questions
- **Exit:** tagged `v0.1.0`; manually tested against a real public + private repo.

### Phase 2 — Write workflows, v0.2.0 (≈1 week)
- [ ] Issues/PR writes, reviews (inline comments, thread replies/resolve)
- [ ] Actions: rerun, dispatch, cancel, `wait_for_workflow_run`
- [ ] Releases (draft by default), `create_branch`, `push_files`
- [ ] Prompts: `review_pr`, `fix_failing_ci`, `triage_issues`
- **Exit:** every write tool has a test asserting the exact request body.

### Phase 3 — Enterprise & auth, v0.3.0 (≈1 week)
- [ ] GHES support + docs, custom CA bundle
- [ ] GitHub App auth (JWT → installation token, auto refresh)
- [ ] `GITHUB_ALLOWED_REPOS`, security-alert tools, `repo_health`, `release_readiness`
- [ ] ETag caching, `test_efficiency.py` request/size budgets

### Phase 4 — Polish & distribution, v1.0.0 (≈1 week)
- [ ] Streamable HTTP transport (optional, for remote/shared use)
- [ ] MCP resources, `draft_release_notes` prompt
- [ ] Publish to PyPI (`uvx gh-insights-mcp`), Docker image, MCP registry listing
- [ ] Demo SVG/GIF, `docs/tools.md`, `docs/auth.md`
- [ ] Optional Jenkins MCP bridge: link a PR's head SHA to Jenkins builds

---

## 8. Testing strategy

| Layer | How |
|-------|-----|
| Config | env parsing, defaults, invalid values, GHES URL derivation |
| Client | auth header, pagination stops at limit, rate-limit retry, error mapping, token redaction |
| Tools | `mcp.Client` against the server, GitHub mocked with `respx`; assert output shape *and* request params/bodies |
| Safety | read-only mode hides writes; toolsets filter correctly; allow-list refuses other repos |
| Efficiency | max requests per insight tool; max output bytes per tool |
| Live (manual, optional) | `pytest -m live` against a throwaway test repo, skipped in CI unless `GITHUB_TOKEN_LIVE` set |

Target: ≥ 90% coverage on `client.py` and `tools/`.

---

## 9. Security checklist

- Recommend **fine-grained PATs** scoped to specific repos; document minimum permissions per
  toolset in `docs/auth.md` (e.g. `dev` read-only needs Contents/Pull requests/Actions: Read).
- Read-only mode documented as the recommended starting point.
- No tools for: deleting repos, editing branch protection, reading secret values, force-push,
  managing org members/billing.
- `merge_pull`, `cancel_workflow_run`, `delete_release` are 🛑 and require confirmation.
- Treat repo content (issues, PR bodies, file contents, logs) as **untrusted input** — it can
  contain prompt-injection text. Tool descriptions and README call this out; outputs are returned
  as data, never as instructions.
- Dependabot + CodeQL enabled on this repo itself.

---

## 10. GitHub repo setup

- **Name:** `gh-insights-mcp`
- **Default branch:** `gh-insights-mcp-main`
- **Branch protection:** require CI green + 1 review on default branch
- **Labels:** `type:bug`, `type:feature`, `type:docs`, `area:<toolset>`, `good first issue`
- **Milestones:** `v0.1.0`, `v0.2.0`, `v0.3.0`, `v1.0.0` (map to phases above)
- **Commits:** Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`); body sections
  Description / Root Cause / Test Case
- **Releases:** tag `vX.Y.Z` → `release.yml` builds and publishes; notes from merged PRs

### Suggested first issues (one per checklist item in Phase 0/1)
1. Bootstrap project skeleton, tooling and CI
2. Implement `GitHubClient` with pagination, rate limits, error mapping
3. Registrar with read/write/destructive + toolsets + read-only mode
4. `whoami` + `get_rate_limit`
5. Repos & Code read tools
6. Issues & Pulls read tools
7. Actions read tools + `get_job_log`
8. `analyze_pr`
9. `analyze_workflow_failure`
10. `my_work`
11. README quick start + tool tables

---

## 11. Risks

| Risk | Mitigation |
|------|------------|
| Overlap with official GitHub MCP server | Focus on insight tools, compact output, Jenkins pairing |
| Rate limits during fan-out | Concurrency cap, ETags, GraphQL batching, quota in errors |
| Huge diffs/logs blow context | Hard truncation, per-file filters, grep/tail options |
| Prompt injection via repo content | Treat as data, document, keep destructive tools confirm-gated |
| GHES API differences | Version-detect via `/meta`, test against GHES fixtures |

---

## 12. Definition of done (per tool)

- [ ] Correct decorator (read / write / destructive)
- [ ] Inputs validated; output bounded and compacted
- [ ] Test in `tests/test_tools.py` (happy path + one error path)
- [ ] Row in the README tool table (with ✏️ / 🛑)
- [ ] Listed in the right toolset group
