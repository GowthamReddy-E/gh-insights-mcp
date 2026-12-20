# gh-insights-mcp

[![CI](https://github.com/GowthamReddy-E/gh-insights-mcp/actions/workflows/ci.yml/badge.svg?branch=gh-insights-mcp-main)](https://github.com/GowthamReddy-E/gh-insights-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)

An open-source [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server that lets AI
assistants (Claude Code, Claude Desktop, Cursor, VS Code and others) work with **GitHub** in all the
ways people use it day to day:

- **Code:** browse files, search code, read history, blame, compare refs, and commit one or many files
- **Pull requests and review:** diffs, CI checks, reviews with inline comments and suggestions,
  resolving threads, auto-merge, merging
- **Issues and planning:** triage, labels, milestones, sub-issues, Projects (v2) boards, Discussions
- **GitHub Actions:** runs, job logs (error lines pulled out for you), artifacts, re-run, dispatch,
  cancel, wait, variables, caches, runners
- **Releases and deployments:** release notes, draft releases, environments, approving deployments,
  Pages
- **Security:** Dependabot, code scanning and secret scanning alerts, advisories, SBOM
- **People and inbox:** notifications, orgs, teams, users, gists, stars, watching
- **Rulesets and branch protection:** create/update/delete repo and org rulesets (required PRs,
  status checks, signed commits, linear history, bypass), effective rules per branch, blocked pushes
- **Administration:** collaborators and invitations, teams and org members, webhooks (with
  deliveries and redelivery), deploy keys, autolinks, environments with reviewers, encrypted
  Actions/Dependabot/Codespaces secrets, security and Actions settings, Pages, custom properties,
  transfer and delete
- **Everything else:** `github_api_get` / `github_api_request` reach any REST endpoint and
  `github_graphql` any GraphQL query (Packages, Codespaces, Copilot, billing, ...), with the same
  read-only mode and allow-list

It has **210 tools in 20 groups**, **6 ready-made prompts**, **8 one-call insight tools** (for
example `analyze_pr` and `analyze_workflow_failure`), a **read-only mode**, toolset presets, a
repository allow-list, and an audit log of every change it makes.

> **Status:** v0.2.0. Tested with an automated suite (unit tests plus end-to-end tests through a
> real MCP client against a mocked GitHub API; every tool is covered).

## Why another GitHub MCP server?

The [official GitHub MCP server](https://github.com/github/github-mcp-server) covers the API
broadly. This one focuses on **answering the question in one call** and keeping the model's
context small:

| You ask | One tool call does |
|---------|-------------------|
| "Review PR #42 / is it ready to merge?" | `analyze_pr`: size and areas changed, CI state **with the failing job's error lines and annotations**, reviews per reviewer, unresolved threads, conflicts, linked issues, and a list of what blocks the merge |
| "Why did CI fail?" | `analyze_workflow_failure`: failed jobs and steps, error lines, annotations, and **commits and files changed since the last green run** |
| "What's red across my org?" | `list_failing_workflows`: the latest default-branch run of every workflow in every repo |
| "What needs my attention?" | `my_work`: reviews you owe, your PRs with CI and review state, assigned issues, notifications |
| "Can we release?" | `release_readiness`: merged PRs grouped by kind, suggested semver bump and tag, CI on `main`, draft notes |
| "Who should review `src/auth/`?" | `find_code_owners`: the matching CODEOWNERS rule plus the people who changed it most recently |
| "How healthy is this repo?" | `repo_health`: CI pass rate, stale PRs, backlog, security alerts, community files |
| "What happened this week?" | `summarize_activity`: merged PRs, issues opened and closed, releases, top contributors |
| "Protect main: PRs, green CI, no force pushes" | `create_ruleset`: plain options (approvals, status checks, signed commits, linear history, bypass) instead of raw rule JSON; `get_branch_rules` shows what applies |

Every response is compacted: user objects become logins, API self-links and node ids are dropped,
and diffs, logs and lists are capped.

## Quick start

There are two ways to add the server. Both take about 5 minutes. **New here? Read the
[usage guide](docs/USAGE.md)**: setup, what to ask, prompts, going from read-only to full access,
and troubleshooting.

<p align="center">
  <img src="docs/demo/usage-tour.svg" alt="Animated tour: review a PR, find why CI failed, triage issues onto a project, prepare a release, merge with confirmation" width="900">
</p>

### Option A: clone + `claude mcp add` (Claude Code)

Pick your OS. Each has its own walkthrough; the steps are the same, only the shell differs.

<details open>
<summary><b>macOS</b> (zsh / bash)</summary>

<p align="center">
  <img src="docs/demo/setup-clone-cli.svg" alt="Animated walkthrough: clone, install, create a GitHub token, claude mcp add, ask what needs attention" width="900">
</p>

```bash
# 1. Install (needs Python 3.11+; on macOS: brew install python@3.12)
git clone https://github.com/GowthamReddy-E/gh-insights-mcp.git
cd gh-insights-mcp
python3.12 -m venv .venv
.venv/bin/pip install -e .

# 2. Create a token: GitHub → Settings → Developer settings → Fine-grained tokens
#    (pick the repos; see "Token permissions" below), then register with Claude Code
#    (read-only to start):
claude mcp add github --scope user \
  -e GITHUB_TOKEN=github_pat_your_token \
  -e GITHUB_READ_ONLY=true \
  -- "$(pwd)/.venv/bin/gh-insights-mcp"

# 3. Check it
claude mcp list        # github: ... ✔ Connected
```

</details>

<details>
<summary><b>Linux</b> (bash; Ubuntu, Debian, Fedora, ...)</summary>

<p align="center">
  <img src="docs/demo/setup-linux.svg" alt="Animated walkthrough on Linux: install Python and git, clone, create a venv, claude mcp add, check the connection" width="900">
</p>

```bash
# 1. Install (needs Python 3.11+)
#    Ubuntu 24.04 / Debian 13: sudo apt install python3 python3-venv git
#    Fedora:                   sudo dnf install python3 git
#    Ubuntu 22.04 ships 3.10: use Option B (uv brings its own Python) instead
git clone https://github.com/GowthamReddy-E/gh-insights-mcp.git
cd gh-insights-mcp
python3 -m venv .venv
.venv/bin/pip install -e .

# 2. Register with Claude Code (read-only to start)
claude mcp add github --scope user \
  -e GITHUB_TOKEN=github_pat_your_token \
  -e GITHUB_READ_ONLY=true \
  -- "$(pwd)/.venv/bin/gh-insights-mcp"

# 3. Check it
claude mcp list        # github: ... ✔ Connected
```

There is no Claude Desktop for Linux; Cursor and VS Code use the JSON config from Option B.

</details>

<details>
<summary><b>Windows</b> (PowerShell)</summary>

<p align="center">
  <img src="docs/demo/setup-windows.svg" alt="Animated walkthrough on Windows PowerShell: winget install Python and Git, clone, create a venv, claude mcp add, check the connection" width="900">
</p>

```powershell
# 1. Install (needs Python 3.11+); open a new PowerShell window afterwards
winget install Python.Python.3.12 Git.Git
git clone https://github.com/GowthamReddy-E/gh-insights-mcp.git
cd gh-insights-mcp
py -3.12 -m venv .venv
.venv\Scripts\pip install -e .

# 2. Register with Claude Code (read-only to start). In PowerShell a backtick ` continues a line
claude mcp add github --scope user `
  -e GITHUB_TOKEN=github_pat_your_token `
  -e GITHUB_READ_ONLY=true `
  -- "$PWD\.venv\Scripts\gh-insights-mcp.exe"

# 3. Check it
claude mcp list        # github: ... ✔ Connected
```

In `cmd.exe` use `^` instead of the backtick and `%CD%` instead of `$PWD`. Paths in JSON
configs need doubled backslashes: `"C:\\Users\\you\\gh-insights-mcp\\.venv\\Scripts\\gh-insights-mcp.exe"`.

</details>

Then start a new Claude Code session and ask, for example: *"What needs my attention on GitHub?"*

### Option B: JSON config, no clone (Claude Desktop, Cursor, VS Code, Claude Code)

<p align="center">
  <img src="docs/demo/setup-json-config.svg" alt="Animated walkthrough: install uv, create a GitHub token, paste the JSON config, restart and check" width="900">
</p>

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) once, then paste this into
your client's MCP config. `uvx` downloads and runs the server (and a matching Python) for you:

| OS | Install uv |
|----|------------|
| macOS | `brew install uv` |
| Linux | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Windows (PowerShell) | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |

```json
{
  "mcpServers": {
    "github": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/GowthamReddy-E/gh-insights-mcp.git@v0.2.0",
               "gh-insights-mcp"],
      "env": {
        "GITHUB_TOKEN": "github_pat_your_token",
        "GITHUB_READ_ONLY": "true",
        "GITHUB_TOOLSETS": "dev"
      }
    }
  }
}
```

| Client | Config file |
|--------|-------------|
| Claude Desktop (macOS) | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Claude Desktop (Windows) | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cursor (macOS / Linux) | `~/.cursor/mcp.json` |
| Cursor (Windows) | `%USERPROFILE%\.cursor\mcp.json` |
| VS Code (any OS) | `.vscode/mcp.json` in the workspace: use `"servers"` instead of `"mcpServers"` and add `"type": "stdio"` |
| Claude Code (shared with the team) | `.mcp.json` in the project, or `claude mcp add-json github '<json>'` |

If the app says it can't find `uvx` (GUI apps don't always see your shell `PATH`), put the full
path in `"command"`: `which uvx` on macOS / Linux, or `where.exe uvx` on Windows (usually
`"C:\\Users\\you\\.local\\bin\\uvx.exe"`; JSON doesn't expand `%USERPROFILE%`).

Fully quit and reopen the app after saving. The first start downloads the server (about 25 s);
later starts are instant. `@v0.2.0` pins the version: change it to upgrade, or drop it to always
run the latest commit. Remote or shared use: `gh-insights-mcp --transport streamable-http`
serves MCP over HTTP.

### Example questions

- "What needs my attention today?" / "Which reviews do I owe?"
- "Review PR #128 in acme/api. Is anything blocking the merge?"
- "Why did the last CI run on main fail, and which commit broke it?"
- "Which workflows are failing across the acme org?"
- "Find where we call `parseConfig` in acme/*, and who owns that code."
- "Show what changed between v1.4.0 and main."
- "Triage the new issues in acme/web: suggest labels and find duplicates."
- "Move issue #55 to 'In progress' on project 3 and assign it to me." *(needs full access)*
- "Re-run the failed jobs of run 123456 and tell me when it's done." *(needs full access)*
- "Are we ready to release acme/cli? Draft the release notes."
- "Any critical Dependabot alerts in acme/api?"
- "Approve the pending production deployment for run 98765." *(destructive: you'll be asked)*
- "Protect main in acme/api: PRs with 1 approval, CI must pass, no force pushes." *(ruleset)*
- "Which rules apply to release/2.0, and why was my push blocked?"
- "Create a webhook on acme/api that sends push and pull_request events to our Jenkins." *(full access)*
- "Set the DEPLOY_TOKEN secret for the prod environment and require my approval to deploy."
- "List our container packages." *(no dedicated tool: uses the API passthrough)*

## Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `GITHUB_TOKEN` | (required, or App auth) | Fine-grained PAT (recommended) or classic PAT |
| `GITHUB_API_URL` | `https://api.github.com` | GitHub Enterprise Server: `https://ghe.example.com/api/v3` |
| `GITHUB_GRAPHQL_URL` | derived | Override the GraphQL endpoint (rarely needed) |
| `GITHUB_READ_ONLY` | `false` | Hide every ✏️ / 🛑 tool (105 read-only tools remain) |
| `GITHUB_TOOLSETS` | all | Groups and/or presets, comma-separated (see below) |
| `GITHUB_DEFAULT_OWNER` | | Lets you say `api` instead of `acme/api` |
| `GITHUB_ALLOWED_REPOS` | any | Allow-list, e.g. `acme/*,me/dotfiles`; tools refuse other repos |
| `GITHUB_CACHE_TTL` | `30` | Seconds to cache reads (then revalidated with ETags; writes clear it) |
| `GITHUB_TIMEOUT` | `30` | Request timeout in seconds |
| `GITHUB_VERIFY_SSL` / `GITHUB_CA_BUNDLE` | `true` / | TLS for GHES with a company CA (the OS trust store is used by default) |
| `GITHUB_AUDIT_LOG` | `~/.gh-insights-mcp/audit.jsonl` | JSON-lines log of every write; `off` to disable the file |
| `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY` or `GITHUB_APP_PRIVATE_KEY_PATH`, `GITHUB_APP_INSTALLATION_ID` | | GitHub App auth instead of a PAT. Installation tokens are refreshed automatically |

A `.env` file in the working directory is read too (see `.env.example`).

**Toolset presets** (mix freely with group names, e.g. `review,issues`):

| Preset | Groups |
|--------|--------|
| `dev` | insights, users, repos, branches, code, pulls, reviews, actions |
| `review` | insights, users, code, pulls, reviews |
| `triage` | insights, users, issues, pulls, actions, notifications |
| `ci` | insights, users, actions, deployments, code |
| `release` | insights, users, repos, branches, code, releases, actions |
| `planning` | insights, users, issues, projects, discussions |
| `security` | insights, users, repos, security, rulesets |
| `admin` | insights, users, repos, branches, rulesets, admin, orgs, security |
| `all` | everything (default) |

Fewer tools means a smaller tool list for the model, which picks the right tool more reliably.

### Token permissions

Fine-grained tokens: grant **only the repositories you need** and these permissions.

| Use | Repository permissions |
|-----|------------------------|
| Read-only (`GITHUB_READ_ONLY=true`) | Metadata, Contents, Issues, Pull requests, Actions, Commit statuses, Deployments: **Read** |
| Issues and PR work | Issues, Pull requests: **Read and write** |
| Pushing files and branches | Contents: **Read and write** (Workflows: write to edit `.github/workflows/*`) |
| Actions (re-run, dispatch, cancel, variables) | Actions: **Read and write**, Variables: **Read and write** |
| Security alerts | Dependabot alerts, Code scanning alerts, Secret scanning alerts: **Read** |
| Projects / Discussions | Projects (org or account permission), Discussions: as needed |
| Rulesets, branch protection, collaborators, deploy keys, autolinks, security and Actions settings, transfer | Administration: **Read and write** |
| Webhooks | Webhooks: **Read and write** (org webhooks: organization *Webhooks*) |
| Secrets / environments / Pages | Secrets, Environments, Pages: **Read and write** (Dependabot secrets: *Dependabot secrets*) |
| Teams, org members, org rulesets | Organization permissions: *Members*, *Administration* |
| Delete a repository | Administration: **Read and write** (classic tokens: `delete_repo` scope) |

When a call fails with 403, the error message names the permission GitHub asked for.

## Tools

✏️ marks tools that change GitHub; 🛑 marks destructive ones (merge, delete, cancel, archive,
approve deployments). MCP clients use these annotations to ask you before running them. Every ✏️/🛑
call is written to the audit log.

**Insights (one call instead of many; start here)** (`insights`, 8 tools)

| Tool | Description |
|------|-------------|
| `analyze_pr` | Everything about a PR in one call: summary, size and changed areas, CI state with the failing checks' error lines and annotations, review decision per reviewer, unresolved review threads, mergeability/conflicts, linked issues, plus an `attention` list of what blocks merging. Start here for 'review this PR', 'is it ready?', 'why is CI red?'. |
| `analyze_workflow_failure` | 'Why did this GitHub Actions run fail?' in one call: failed jobs and steps, error lines from the logs, annotations, and what changed (commits, files) since the last successful run of the same workflow on the same branch. Without `run_id`, analyses the latest failed run (optionally of `workflow` / on `branch`). |
| `list_failing_workflows` | 'What's red?': for each workflow, the latest run on the default branch, keeping the failing ones. Pass `repo`, or `org` to scan its `max_repos` most recently pushed (non-archived) repositories. |
| `repo_health` | Health report for a repository in one call: activity, open/stale PRs and issues, CI pass rate on the default branch, latest release, community files, open security alerts, plus `flags` for anything that needs attention. |
| `release_readiness` | 'Are we ready to release, and what's in it?': commits and merged PRs since `base` (default: latest release tag) on `head` (default branch), grouped as breaking / feature / fix / maintenance / other with a suggested semver bump, CI status of `head`, open PRs still targeting it, and a draft of GitHub's generated release notes. |
| `my_work` | 'What needs my attention?': PRs waiting for my review, my open PRs with CI and review state, issues assigned to me, and unread notifications that involve me. Optionally limited to one `org`. |
| `find_code_owners` | 'Who owns this code / who should review it?': the CODEOWNERS rule matching `path` (file or directory) and the people who changed it most recently. |
| `summarize_activity` | 'What happened lately?': merged PRs, opened and closed issues, releases, commits and top contributors in the last `days` days. Good for standups and weekly reports. |

**Users & account** (`users`, 4 tools)

| Tool | Description |
|------|-------------|
| `whoami` | Who the token belongs to, its scopes (classic PATs), the API in use and the remaining rate limit. Call first when other tools fail with 401/403. |
| `get_rate_limit` | Remaining API quota per resource (core REST, search, graphql, ...). |
| `get_user` | Public profile of a user or organization. |
| `search_users` | Search users/orgs with GitHub search syntax, e.g. 'jane location:berlin', 'type:org kubernetes', 'followers:>1000 language:go'. |

**Repositories** (`repos`, 15 tools)

| Tool | Description |
|------|-------------|
| `get_repo` | Repository details: description, visibility, default branch, topics, stats, license, languages (bytes per language) and enabled features. `repo` is 'owner/name'. |
| `list_repos` | List repositories of a user or org (`owner`), or of the authenticated user when empty (including private repos and those you collaborate on). |
| `search_repos` | Search repositories with GitHub search syntax, e.g. 'mcp server language:python stars:>100', 'org:my-org topic:api archived:false'. |
| `list_contributors` | Top contributors by commit count. |
| `list_collaborators` | Collaborators and their permission level (needs push access to the repo). |
| `list_forks` | Forks of a repository, newest first. |
| `get_repo_traffic` | Views, clones, top referrers and popular paths for the last 14 days (needs push access). |
| `list_webhooks` | Webhooks configured on a repo with their events and last delivery status (admin access). Secrets are never returned by GitHub. |
| `list_starred` | Repositories starred by a user (yourself when empty), most recently starred first. |
| `create_repo` ✏️ | Create a repository for yourself, or in `org`. Private by default; `auto_init` adds a README so the repo has a default branch. |
| `fork_repo` ✏️ | Fork a repository into your account or `organization`. |
| `update_repo` ✏️ | Change repository settings. Only the fields you pass are changed. Visibility and archiving are separate (archive_repo) on purpose. |
| `archive_repo` 🛑 | Archive (read-only for everyone) or unarchive a repository. Needs admin. |
| `star_repo` ✏️ | Star (or unstar with star=false) a repository. |
| `watch_repo` ✏️ | Subscribe to (watch), ignore, or unwatch a repository's notifications. |

**Branches & tags** (`branches`, 8 tools)

| Tool | Description |
|------|-------------|
| `list_branches` | List branches with their head commit and whether they are protected. |
| `get_branch` | Branch head commit plus a summary of its protection rules (required reviews and status checks, admin enforcement, linear history, ...). |
| `list_tags` | Tags, newest first (by creation order on GitHub). |
| `create_branch` ✏️ | Create `branch` from `from_ref` (branch, tag or sha; default branch when empty). |
| `rename_branch` ✏️ | Rename a branch. Open PRs and branch protection are updated by GitHub. |
| `create_tag` ✏️ | Create a tag at `ref` (branch/sha). With `message`, an annotated tag is created. |
| `delete_branch` 🛑 | Delete a branch. Refuses the default branch. |
| `delete_tag` 🛑 | Delete a tag. A release that points at it stays but loses its tag; delete it first. |

**Code, files & commits** (`code`, 14 tools)

| Tool | Description |
|------|-------------|
| `get_file_contents` | Read a text file. Use `start_line`/`end_line` (1-based, inclusive) for a slice of a big file; output is capped at `max_chars`. `ref` = branch, tag or sha (default branch when empty). For a directory, use list_directory. |
| `list_directory` | List a directory (repo root when `path` is empty): name, type (file/dir/symlink/ submodule) and size. |
| `get_tree` | All file paths in the repo (recursive), optionally filtered by `path_prefix` ('src/') and a glob `pattern` ('*.py', '**/Dockerfile'). Good for getting an overview of a codebase in one call. |
| `get_readme` | The repository README (rendered as raw markdown). |
| `search_code` | Search code with GitHub code-search syntax, e.g. 'useEffect repo:owner/app', 'org:my-org path:**/*.tf aws_s3_bucket', 'filename:Dockerfile FROM node'. Returns paths and matching fragments. |
| `list_commits` | Commit history of a branch/sha (default branch when empty), optionally only commits touching `path`, by `author` (login or email), or in a time window (ISO 8601). |
| `get_commit` | One commit: full message, author, stats and changed files (with diff hunks, each truncated to `max_patch_chars`). |
| `compare_refs` | What changed between two refs (branches, tags or shas): ahead/behind counts, commits and changed files. Example: base='v1.2.0', head='main'. |
| `search_commits` | Search commits across GitHub, e.g. 'fix memory leak repo:owner/name', 'author:jane org:my-org committer-date:>2026-01-01'. |
| `get_blame` | Who last changed each line range of a file (git blame), with commit and date. Limit to a range with `start_line`/`end_line`. |
| `get_commit_checks` | CI status of a commit/branch/tag: overall state, failing and pending checks, every check run (Actions + apps) and legacy commit status. |
| `create_or_update_file` ✏️ | Create or overwrite one file in a single commit. For an existing file the current blob `sha` is looked up automatically when not given. For several files use push_files. |
| `push_files` ✏️ | Commit several files at once (one commit) to an existing `branch`. `files` maps path -> new full content; `delete_paths` removes files in the same commit. |
| `delete_file` 🛑 | Delete one file in a new commit. |

**Issues** (`issues`, 23 tools)

| Tool | Description |
|------|-------------|
| `list_issues` | Issues of a repo (pull requests excluded). `labels` is comma-separated; `assignee` may be a login, 'none' or '*'; `milestone` a number, 'none' or '*'; `since` ISO 8601. |
| `search_issues` | Search issues AND pull requests with GitHub search syntax, across repos. Examples: 'repo:o/r is:issue is:open label:bug', 'org:my-org is:pr review-requested:@me', 'is:issue assignee:@me is:open', 'is:pr is:merged merged:>2026-01-01 author:jane'. |
| `get_issue` | An issue with its body, its first `comments_limit` comments, and cross-references (linked PRs and issues that mention it) from the timeline. |
| `list_issue_comments` | Comments on an issue or pull request (conversation tab), oldest first. |
| `list_labels` | Labels defined in a repo. |
| `list_milestones` | Milestones with progress (open/closed issue counts) and due dates. |
| `list_sub_issues` | Sub-issues (child tasks) of an issue. |
| `create_issue` ✏️ | Open a new issue. `type` sets the org issue type (e.g. 'Bug') where enabled. |
| `update_issue` ✏️ | Edit or close/reopen an issue (also works for PR title/body/labels/assignees). Only passed fields change; `labels`/`assignees` REPLACE the current lists (use add_labels to append). milestone=0 removes the milestone. |
| `add_issue_comment` ✏️ | Comment on an issue or pull request (conversation tab). For inline code comments on a PR use create_review. |
| `update_issue_comment` ✏️ | Edit an issue/PR conversation comment. |
| `delete_issue_comment` 🛑 | Delete an issue/PR conversation comment. |
| `add_labels` ✏️ | Add labels to an issue/PR (keeps existing ones). Returns the resulting labels. |
| `remove_label` ✏️ | Remove one label from an issue/PR. Returns the remaining labels. |
| `add_assignees` ✏️ | Add (or with remove=true, remove) assignees on an issue/PR. |
| `create_label` ✏️ | Create a label. `color` is a hex code without '#'. |
| `update_label` ✏️ | Rename or recolor a label, or change its description. |
| `delete_label` 🛑 | Delete a label from the repo (removes it from every issue/PR). |
| `create_milestone` ✏️ | Create a milestone. `due_on` is ISO 8601, e.g. '2026-12-31T00:00:00Z'. |
| `update_milestone` ✏️ | Edit or close a milestone. |
| `add_sub_issue` ✏️ | Make issue `sub_issue_number` (same repo) a sub-issue of `number`. |
| `lock_issue` ✏️ | Lock (or unlock) the conversation on an issue/PR. |
| `add_reaction` ✏️ | React with an emoji to an issue/PR (`issue_number`), a conversation comment (`comment_id`) or an inline review comment (`review_comment_id`). |

**Pull requests** (`pulls`, 13 tools)

| Tool | Description |
|------|-------------|
| `list_pulls` | Pull requests of a repo. `base` filters by target branch; `head` by source as 'user:branch'. For cross-repo or richer filters (author, review state, label) use search_issues with 'is:pr'. |
| `get_pull` | A pull request: body, branches, head sha, mergeability, size, review requests and merge info. For everything at once (CI, reviews, threads) use analyze_pr. |
| `get_pull_diff` | Unified diff of a PR. Filter with `paths` (comma-separated globs, e.g. 'src/*.py,*.md'). Each file's diff is capped at `max_chars_per_file`, the total at `max_chars`; skipped files are listed so you can fetch them with a narrower filter. |
| `list_pull_files` | Files changed in a PR with status and +/- line counts (no diff). |
| `list_pull_commits` | Commits in a PR, oldest first. |
| `get_pull_checks` | CI state of a PR's head commit: overall state, failing/pending checks and all check runs. For the failure reason use analyze_pr or analyze_workflow_failure. |
| `create_pull` ✏️ | Open a pull request from `head` (branch, or 'user:branch' for a fork) into `base` (default branch when empty). |
| `update_pull` ✏️ | Edit a PR's title/body/base branch, or close/reopen it. Labels and assignees: use add_labels / update_issue. Draft state: set_pull_draft. |
| `set_pull_draft` ✏️ | Mark a PR ready for review (draft=false) or convert it back to a draft. |
| `request_reviewers` ✏️ | Request (or with remove=true, un-request) reviews from users and/or teams (team slugs). |
| `update_pull_branch` ✏️ | Merge the latest base branch into the PR branch ('Update branch' button). |
| `set_auto_merge` ✏️ | Enable auto-merge (merges once required checks and reviews pass) or disable it. The repo must allow auto-merge. |
| `merge_pull` 🛑 | Merge a pull request. Pass `expected_head_sha` to refuse if new commits were pushed since you reviewed it. `delete_branch` removes the head branch afterwards (same-repo PRs only). |

**Code review** (`reviews`, 8 tools)

| Tool | Description |
|------|-------------|
| `list_reviews` | Submitted reviews on a PR and the latest decision per reviewer (APPROVED, CHANGES_REQUESTED, COMMENTED, DISMISSED). |
| `list_review_threads` | Inline review conversations on a PR, grouped by thread with resolved/outdated state. Use the thread `id` with resolve_review_thread and a comment id with reply_to_review_comment. |
| `list_review_comments` | All inline (diff) comments on a PR, flat, oldest first. |
| `create_review` ✏️ | Submit a PR review: approve, request changes, or comment, optionally with inline comments on specific lines. In a comment body, a ```suggestion fenced block proposes replacement code the author can apply with one click. |
| `add_review_comment` ✏️ | Add a single inline comment on a PR line without submitting a full review. |
| `reply_to_review_comment` ✏️ | Reply in an inline review thread (comment_id = any comment of that thread). |
| `resolve_review_thread` ✏️ | Resolve (or unresolve) a review thread by its id from list_review_threads. |
| `dismiss_review` 🛑 | Dismiss a submitted review (e.g. a stale 'changes requested'). Needs write access. |

**GitHub Actions** (`actions`, 20 tools)

| Tool | Description |
|------|-------------|
| `list_workflows` | Workflows defined in a repo: id, name, file path and state (active/disabled). |
| `list_workflow_runs` | Recent workflow runs, newest first. Filter by `workflow` (id or file name like 'ci.yml'), branch, status/conclusion, event (push, pull_request, schedule, workflow_dispatch...), actor, head sha or `created` ('>=2026-12-01'). |
| `get_workflow_run` | One workflow run with its jobs (and failed steps). For 'why did it fail' use analyze_workflow_failure. |
| `list_run_jobs` | Jobs of a run with every step's status (all attempts with filter='all'). |
| `get_job_log` | Log of one Actions job. mode='errors' (default) returns the blocks around error lines; 'tail'/'head' the last/first `lines`; 'grep' lines matching regex `pattern` with context; 'full' everything up to `max_chars`. |
| `list_run_artifacts` | Artifacts uploaded by a run (name, size, expiry). |
| `get_artifact` | Download an artifact (zip, max 20 MB) and list its files. Text files matching `read_files` (comma-separated globs, e.g. '*.xml,report/*.txt') are returned. |
| `list_actions_secrets` | Names (never values) of Actions secrets for a repo or one of its environments. |
| `list_actions_variables` | Actions configuration variables (names and values) for a repo or environment. |
| `list_actions_caches` | Actions caches (key, ref, size, last used) and total usage. |
| `list_runners` | Self-hosted runners of a repo or org: status (online/offline), busy, labels. Needs admin access. |
| `wait_for_workflow_run` | Wait until a run completes (or `timeout_seconds`, max 1800) and return its conclusion. Sends progress updates while waiting. |
| `rerun_workflow_run` ✏️ | Re-run a workflow run: only the failed jobs (default) or all jobs, optionally with debug logging. |
| `rerun_job` ✏️ | Re-run a single job (and the jobs that depend on it). |
| `dispatch_workflow` ✏️ | Start a workflow that has a `workflow_dispatch` trigger on `ref` (default branch when empty) with `inputs`. With wait=true, waits for the run to finish and returns its conclusion. |
| `set_workflow_enabled` ✏️ | Enable or disable a workflow (disabled workflows don't trigger). |
| `set_actions_variable` ✏️ | Create or update an Actions configuration variable (not a secret). |
| `cancel_workflow_run` 🛑 | Cancel a queued or running workflow run (`force` skips `always()` steps). |
| `delete_workflow_run` 🛑 | Delete a workflow run and its logs. |
| `delete_actions_cache` 🛑 | Delete an Actions cache by id, or every cache with exactly `key`. |

**Releases** (`releases`, 6 tools)

| Tool | Description |
|------|-------------|
| `list_releases` | Releases (incl. drafts if you have push access), newest first. |
| `get_release` | A release with its notes and assets: by `tag`, by `release_id`, or the latest published release when both are empty. |
| `generate_release_notes` | Preview GitHub's auto-generated release notes for `tag` (does not create anything). `previous_tag` defaults to the latest release; `target` is the branch/sha if the tag doesn't exist yet. |
| `create_release` ✏️ | Create a release (a DRAFT by default; publish with update_release draft=false). The tag is created from `target` (branch/sha) if it doesn't exist. `generate_notes` fills in GitHub's auto-generated notes. |
| `update_release` ✏️ | Edit a release; draft=false publishes a draft. |
| `delete_release` 🛑 | Delete a release (the git tag stays; use delete_tag to remove it). |

**Deployments & environments** (`deployments`, 5 tools)

| Tool | Description |
|------|-------------|
| `list_environments` | Deployment environments with their protection rules (required reviewers, wait timer, branch policy). |
| `list_deployments` | Recent deployments (newest first) with their latest status (success, failure, in_progress, ...): what is deployed where. |
| `list_pending_deployments` | Environments a workflow run is waiting on for approval, and whether you can approve. |
| `review_pending_deployment` 🛑 | Approve or reject a run's deployment to protected environments (ids from list_pending_deployments). Approving can deploy to production: confirm with the user. |
| `get_pages_site` | GitHub Pages: URL, build status, source branch and the latest build. |

**Security** (`security`, 7 tools)

| Tool | Description |
|------|-------------|
| `list_code_scanning_alerts` | Code scanning (CodeQL etc.) alerts for a repo or org: rule, severity, file and line. |
| `list_dependabot_alerts` | Dependabot alerts (vulnerable dependencies) for a repo or org: package, severity, vulnerable range and the first patched version. |
| `list_secret_scanning_alerts` | Secret scanning alerts (leaked credentials) for a repo or org. The secret itself is never returned, only its type and where it was found. |
| `list_repo_security_advisories` | Security advisories published or drafted by the repository maintainers. |
| `get_sbom` | Software bill of materials: dependency packages and versions from the dependency graph. |
| `dismiss_dependabot_alert` ✏️ | Dismiss a Dependabot alert with a reason. |
| `dismiss_code_scanning_alert` ✏️ | Dismiss a code scanning alert with a reason. |

**Notifications** (`notifications`, 3 tools)

| Tool | Description |
|------|-------------|
| `list_notifications` | Your notifications (unread only unless all=true), optionally for one repo or only threads you participate in. `reason` tells why (review_requested, mention, assign, ci_activity, ...). |
| `mark_notifications_read` ✏️ | Mark one thread (`thread_id`) read, or with done=true mark it done (removes it from the inbox). Without thread_id, marks everything (or everything in `repo`) read. |
| `set_thread_subscription` ✏️ | Mute (ignored=true) or unmute a notification thread. |

**Discussions** (`discussions`, 6 tools)

| Tool | Description |
|------|-------------|
| `list_discussion_categories` | Discussion categories of a repo (Q&A categories are answerable). |
| `list_discussions` | Recent discussions, newest activity first; filter by category name/slug and, for Q&A, answered state. |
| `get_discussion` | A discussion with its body, accepted answer and comments (with replies). |
| `create_discussion` ✏️ | Start a discussion in a category (name or slug). |
| `add_discussion_comment` ✏️ | Comment on a discussion (id from get_discussion), or reply to one of its comments. |
| `mark_discussion_answer` ✏️ | Mark a comment as the accepted answer of a Q&A discussion (or unmark it). |

**Projects (v2)** (`projects`, 6 tools)

| Tool | Description |
|------|-------------|
| `list_projects` | Projects (v2) of a user or organization. |
| `get_project` | A project with its fields (and the options of single-select fields like Status). |
| `list_project_items` | Items (issues, PRs, draft notes) on a project with all their field values (Status, Priority, Iteration, ...). |
| `add_project_item` ✏️ | Add an issue or PR (`repo` + `issue_number`) to a project, or create a draft item (`draft_title`). Returns the new item id for update_project_item_field. |
| `update_project_item_field` ✏️ | Set a field on a project item by field NAME, e.g. field='Status', value='In progress'. Works for single-select (option name), iteration (title), text, number and date (YYYY-MM-DD) fields. value='' clears the field. |
| `archive_project_item` 🛑 | Archive (hide) or unarchive a project item. |

**Organizations & teams** (`orgs`, 6 tools)

| Tool | Description |
|------|-------------|
| `list_my_orgs` | Organizations you belong to. |
| `get_org` | Organization profile and counts. |
| `list_org_members` | Logins of organization members (optionally only admins). |
| `list_teams` | Teams of an organization (slug, name, privacy, parent). |
| `list_team_members` | Logins of a team's members (including child teams). |
| `list_team_repos` | Repositories a team has access to, with its permission. |

**Gists** (`gists`, 5 tools)

| Tool | Description |
|------|-------------|
| `list_gists` | Gists of a user, or your own (incl. secret ones) when empty. |
| `get_gist` | A gist with the contents of its files. |
| `create_gist` ✏️ | Create a gist (secret by default). `files` maps file name -> content. |
| `update_gist` ✏️ | Change gist files (name -> new content), delete files, or edit the description. |
| `delete_gist` 🛑 | Delete a gist. |

**Rulesets & branch protection** (`rulesets`, 9 tools)

| Tool | Description |
|------|-------------|
| `list_rulesets` | Rulesets of a repo (incl. ones inherited from its org when include_parents) or of an org: id, name, target (branch/tag/push), enforcement (active/evaluate/disabled). |
| `get_ruleset` | One ruleset in full: conditions (which branches/tags/repos), every rule with its parameters, and who can bypass it. |
| `get_branch_rules` | Rules that actually apply to a branch, from all rulesets (repo and org), with the ruleset each rule comes from. Answers "why was my push / merge blocked?". |
| `list_rule_suites` | Recent ruleset evaluations (pushes checked against rulesets): who pushed what and whether it passed, failed or bypassed. Use result='fail' to find blocked pushes. |
| `create_ruleset` ✏️ | Create a ruleset (the modern branch/tag protection). Defaults protect the default branch against force pushes and deletion; add require_pull_request, required_status_checks (check names, e.g. ["test (3.12)"]), signed commits, linear history. include/exclude are ref patterns: "~DEFAULT_BRANCH", "~ALL", "refs/heads/release/*". Org rulesets: repositories = name patterns (default all). enforcement='disabled' saves it without enforcing; 'evaluate' (dry run, reports what would be blocked) needs GitHub Enterprise. extra_rules and bypass_actors take raw GitHub objects for anything not covered here. |
| `update_ruleset` ✏️ | Change a ruleset. Only the fields you pass change. rules and bypass_actors REPLACE the whole list: get_ruleset first and send the edited list. Common use: switch enforcement between 'active' and 'disabled' ('evaluate' needs GitHub Enterprise), or add a branch pattern to include. |
| `delete_ruleset` 🛑 | Delete a ruleset: its protections stop immediately. Confirm with the user; to pause a ruleset instead, update_ruleset(enforcement='disabled'). |
| `set_branch_protection` 🛑 | Set classic branch protection on one branch. REPLACES the branch's current protection (get_branch shows it). required_approvals=None means no PR required. Rulesets (create_ruleset) are the newer, more flexible option. |
| `delete_branch_protection` 🛑 | Remove classic branch protection from a branch (anyone with write access can then force-push or delete it). Rulesets are not affected. Confirm with the user. |

**Administration (access, webhooks, keys, environments, secrets, settings)** (`admin`, 40 tools)

| Tool | Description |
|------|-------------|
| `get_collaborator_permission` | A user's effective permission on a repo (admin/maintain/write/triage/read/none). |
| `add_collaborator` ✏️ | Invite a user to a repo (or change an existing collaborator's permission). 'push' is write access. The user must accept the invitation for new access. |
| `remove_collaborator` 🛑 | Remove a collaborator's access to a repo (they lose access to private repos and their forks of them). Confirm with the user. |
| `list_repo_invitations` | Pending invitations to a repo (who was invited, with what permission). |
| `cancel_repo_invitation` ✏️ | Withdraw a pending repo invitation. |
| `list_my_repo_invitations` | Repo invitations waiting for you to accept. |
| `respond_to_repo_invitation` ✏️ | Accept (or decline) a repo invitation sent to you. |
| `create_team` ✏️ | Create a team in an org ('closed' = visible to org members). maintainers are logins that become team maintainers. |
| `set_team_repo_permission` ✏️ | Give a team access to a repo, or change its permission. |
| `remove_team_repo` 🛑 | Remove a team's access to a repo. Confirm with the user. |
| `set_team_membership` ✏️ | Add a user to a team (invites them to the org first if needed) or change role. |
| `remove_team_member` 🛑 | Remove a user from a team (they stay in the org). Confirm with the user. |
| `set_org_membership` 🛑 | Invite a user to an org, or change a member's role. 'admin' makes them an org owner (full control): confirm with the user. |
| `remove_org_member` 🛑 | Remove a user from an org: they lose access to all its private repos. Confirm. |
| `create_webhook` ✏️ | Create a repo or org webhook. events: e.g. ["push", "pull_request"] (default push; ["*"] = everything). secret signs deliveries (X-Hub-Signature-256); it is never returned. |
| `update_webhook` ✏️ | Change a webhook's URL, events, secret or active flag (only what you pass). |
| `delete_webhook` 🛑 | Delete a webhook: the receiving service stops getting events. Confirm. |
| `ping_webhook` ✏️ | Send a 'ping' event to a webhook to test it; see list_webhook_deliveries. |
| `list_webhook_deliveries` | Recent deliveries of a webhook with HTTP status and duration: why didn't my service get the event? |
| `redeliver_webhook_delivery` ✏️ | Send a past webhook delivery again (e.g. after fixing the receiving service). |
| `list_deploy_keys` | SSH deploy keys of a repo (title, read-only or read-write, last used). |
| `add_deploy_key` ✏️ | Add an SSH deploy key (public key, e.g. 'ssh-ed25519 AAAA...'). read_only=False lets the key push. |
| `delete_deploy_key` 🛑 | Delete a deploy key: anything using it loses access. Confirm with the user. |
| `list_autolinks` | Autolink references (e.g. 'JIRA-123' becomes a link to your tracker). |
| `create_autolink` ✏️ | Link references like 'JIRA-123' to a URL. url_template must contain <num>, e.g. 'https://jira.example.com/browse/JIRA-<num>'. |
| `delete_autolink` 🛑 | Delete an autolink reference. Confirm with the user. |
| `create_or_update_environment` ✏️ | Create or update a deployment environment. reviewers: user logins and/or teams as 'org/team-slug' who must approve deployments (max 6). protected_branches_only: only protected branches may deploy. Passing a field replaces its current value. |
| `delete_environment` 🛑 | Delete a deployment environment with its secrets, variables and protection rules. Confirm with the user. |
| `set_secret` ✏️ | Create or update an encrypted secret (Actions, Dependabot or Codespaces) for a repo, a repo environment or an org (visibility applies to org secrets). The value is encrypted locally with GitHub's public key and never returned or logged. |
| `delete_secret` 🛑 | Delete an encrypted secret. Workflows that use it will fail. Confirm with the user. |
| `delete_actions_variable` 🛑 | Delete an Actions configuration variable from a repo or environment. Confirm. |
| `get_security_settings` | Which security features are on (true/false) for a repo: Dependabot alerts and security updates, secret scanning and push protection, private vulnerability reporting. |
| `set_security_settings` ✏️ | Turn repo security features on or off (only the ones you pass). Security updates need Dependabot alerts on. Some features need GitHub Advanced Security on private repos. |
| `get_actions_settings` | Actions settings of a repo: enabled, which actions are allowed, and the default GITHUB_TOKEN permissions for workflows. |
| `set_actions_settings` ✏️ | Change Actions settings (only what you pass): enable/disable Actions, allowed actions, default GITHUB_TOKEN permissions ('read' is the safe default), and whether workflows may approve PRs. |
| `configure_pages` ✏️ | Enable or reconfigure GitHub Pages. build_type='workflow' deploys from an Actions workflow; 'legacy' publishes a branch (branch + path). cname sets a custom domain ("" removes it). |
| `get_custom_properties` | Custom property values of a repo (org-defined metadata like team or tier). |
| `set_custom_properties` ✏️ | Set custom property values on a repo, e.g. {"team": "payments", "tier": "1"}. null removes a value. Properties must be defined by the org first. |
| `transfer_repo` 🛑 | Transfer a repo to another user or org. Links redirect, but access changes. Confirm with the user. |
| `delete_repo` 🛑 | PERMANENTLY delete a repository with its issues, PRs, wiki and releases. Needs the delete_repo scope. confirm_name must repeat the full 'owner/name'. Always confirm with the user first; archive_repo is the reversible alternative. |

**GitHub API passthrough (everything else)** (`api`, 4 tools)

| Tool | Description |
|------|-------------|
| `github_api_get` | GET any GitHub REST endpoint, for features without a dedicated tool. path is relative to the API, e.g. path='/repos/o/r/topics', or path='/orgs/acme/packages' with params={"package_type": "container"}. Prefer the dedicated tools: their output is smaller and they handle pagination. |
| `github_api_request` 🛑 | Call any GitHub REST endpoint that changes something (POST/PUT/PATCH/DELETE), for features without a dedicated tool. Can do anything the token allows, including irreversible changes: say exactly what will happen and confirm with the user first. |
| `github_graphql` | Run a read-only GitHub GraphQL query (no mutations), for data the REST API and the dedicated tools don't expose well. Ask only for the fields you need and use first:N. |
| `github_graphql_mutation` 🛑 | Run a GitHub GraphQL mutation, for changes without a dedicated tool. Confirm with the user first: say exactly what it will change. |

## Prompts

Clients show these as slash commands (in Claude Code: `/mcp__github__review_pr`).

| Prompt | What it does |
|--------|--------------|
| `review_pr` | Thorough code review: summary, blockers with file:line, suggestions, CI, verdict |
| `fix_failing_ci` | Root cause of a failed Actions run, with evidence and a fix |
| `triage_issues` | Type, priority, labels and duplicates for new issues |
| `draft_release_notes` | Release readiness plus user-facing notes |
| `standup` | What needs my attention today |
| `health_report` | Repo health with prioritised recommendations |

## Security

- **Start read-only** (`GITHUB_READ_ONLY=true`), use a fine-grained token limited to the repos
  you need, and add `GITHUB_ALLOWED_REPOS` for a hard boundary.
- Issue and PR text, comments, files and logs are written by other people. They can contain
  **prompt-injection** text. The server instructions tell the model to treat that content as data,
  and destructive tools are marked so your client asks for confirmation.
- The token is sent only to `GITHUB_API_URL`. It is never logged or echoed. Redirects to
  log/artifact storage don't carry it.
- Secret values are never returned. Secret-scanning alerts are fetched with `hide_secret=true`.

See [SECURITY.md](SECURITY.md) for reporting vulnerabilities.

## Development

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q          # unit + end-to-end tests (GitHub mocked with respx)
.venv/bin/ruff check .
.venv/bin/python scripts/gen_tool_tables.py   # regenerate the tool tables above
.venv/bin/python scripts/live_check.py       # run every read tool against real GitHub (read-only)
```

See [CONTRIBUTING.md](CONTRIBUTING.md), the [usage guide](docs/USAGE.md), the
[demo generator](docs/demo/README.md) and the [project plan](PROJECT_PLAN.md).

## License

MIT
