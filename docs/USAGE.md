# How to use gh-insights-mcp

This guide walks from first setup to everyday use. For the full tool list see the
[README](../README.md#tools).

<p align="center">
  <img src="demo/usage-tour.svg" alt="Animated tour: review a PR, find why CI failed, triage issues onto a project, prepare a release, merge with confirmation" width="900">
</p>

## 1. Set it up (5 minutes)

1. **Create a token.** On github.com go to Settings → Developer settings → Personal access tokens →
   **Fine-grained tokens** → Generate new token.
   - *Repository access:* only the repos you want the assistant to see.
   - *Permissions:* start with **Read** on Contents, Issues, Pull requests, Actions, Commit
     statuses, Metadata. Add more later (see [Token permissions](../README.md#token-permissions)).
2. **Add the server to your client.** Pick one:
   - **Claude Code, from a clone:** see the [Quick start](../README.md#quick-start). It has
     macOS, Linux and Windows (PowerShell) steps, each with its own walkthrough. On Windows the
     server is `.venv\Scripts\gh-insights-mcp.exe`; elsewhere `.venv/bin/gh-insights-mcp`.
   - **Any client, no clone:** paste the JSON config with `uvx` (Option B in the README).
3. **Check it.** `claude mcp list` should show `github: ... ✔ Connected`. Other clients list `github`
   among their connected servers or tools.
4. **Start a new session** and ask: *"Who am I on GitHub?"* The assistant calls `whoami` and shows
   your login, token type and remaining rate limit. If that works, everything works.

## 2. Ask in plain language

You don't need tool names. Say what you want and name the repo as `owner/name` (or set
`GITHUB_DEFAULT_OWNER=acme` and just say `api`).

| You want to… | Say something like | Tools the assistant uses |
|--------------|--------------------|--------------------------|
| Start your day | "What needs my attention on GitHub?" | `my_work` |
| Review a PR | "Review acme/api#128. Anything blocking the merge?" | `analyze_pr`, `get_pull_diff`, `get_file_contents` |
| Fix red CI | "Why did the last CI run on main fail?" | `analyze_workflow_failure`, `get_job_log` |
| See what's broken | "Which workflows are failing in the acme org?" | `list_failing_workflows` |
| Understand code | "Where do we parse the config in acme/api, and who owns it?" | `search_code`, `get_tree`, `find_code_owners` |
| See history | "What changed between v1.4.0 and main?" | `compare_refs`, `list_commits`, `get_blame` |
| Triage | "Triage the new issues in acme/web and suggest labels" | `list_issues`, `search_issues`, `list_labels` |
| Plan | "Put the open bugs on project 3 as Todo" | `list_projects`, `add_project_item`, `update_project_item_field` |
| Release | "Are we ready to release acme/cli? Draft the notes." | `release_readiness`, `create_release` |
| Ship | "Merge #19 with squash and delete the branch" | `merge_pull` 🛑 |
| Operate CI | "Re-run the failed jobs of run 9182 and tell me when it's done" | `rerun_workflow_run`, `wait_for_workflow_run` |
| Deploy | "Is anything waiting for approval to deploy to production?" | `list_pending_deployments`, `review_pending_deployment` 🛑 |
| Security | "Any critical Dependabot alerts in acme/api?" | `list_dependabot_alerts`, `repo_health` |
| Report | "Summarise what happened in acme/api this week" | `summarize_activity` |
| Inbox | "Show my unread notifications and mark the CI ones done" | `list_notifications`, `mark_notifications_read` |

**Tip:** ask follow-ups in the same session. After `analyze_pr` the assistant already knows the PR
and can go on with "post that as a review", "fix the failing test" or "resolve the threads I
answered".

## 3. Use the ready-made prompts

Prompts are slash commands that run a whole workflow with a good answer format. In Claude Code type
`/mcp__github__` and pick one; other clients list them in their prompt or attachment menu.

| Prompt | Example |
|--------|---------|
| `review_pr` | `/mcp__github__review_pr acme/api 128` |
| `fix_failing_ci` | `/mcp__github__fix_failing_ci acme/api` |
| `triage_issues` | `/mcp__github__triage_issues acme/web` |
| `draft_release_notes` | `/mcp__github__draft_release_notes acme/cli` |
| `standup` | `/mcp__github__standup` |
| `health_report` | `/mcp__github__health_report acme/api` |

## 4. Go from read-only to full access

Start with `GITHUB_READ_ONLY=true` (105 tools, nothing can change). When you're comfortable:

1. Give the token write permissions for what you need (Issues, Pull requests, Contents, Actions).
2. Remove `GITHUB_READ_ONLY` (or set it to `false`) and restart the client.
3. Optionally add `GITHUB_ALLOWED_REPOS=acme/*` so tools refuse every other repo.

Tools that change GitHub are marked ✏️ (write) or 🛑 (destructive: merge, delete, cancel,
archive, approve deployments, delete rulesets/webhooks/secrets, raw API writes). Your MCP client asks before running them unless you've allowed them
in its permission settings. Every change is logged to `~/.gh-insights-mcp/audit.jsonl`:

```bash
tail -n 5 ~/.gh-insights-mcp/audit.jsonl
```

## 5. Admin work and anything else GitHub can do

| You want to… | Say something like | Tools |
|--------------|--------------------|-------|
| Protect main | "Protect main in acme/api: PR with 1 approval, CI must pass, no force pushes" | `create_ruleset` |
| Pause or audit rules | "Disable the protect-main ruleset" / "Which pushes were blocked this week?" | `update_ruleset`, `list_rule_suites` |
| Why was my push blocked? | "Which rules apply to release/2.0?" | `get_branch_rules` |
| Give access | "Give @jane write access to acme/api" / "Give team ops maintain" | `add_collaborator`, `set_team_repo_permission` |
| Secrets | "Set the DEPLOY_TOKEN secret for the prod environment" | `set_secret` (encrypted locally) |
| Webhooks | "Why isn't our Slack hook getting events? Redeliver the failed ones" | `list_webhook_deliveries`, `redeliver_webhook_delivery` |
| Harden a repo | "Turn on Dependabot alerts, security updates and push protection" | `set_security_settings` |
| Anything else | "List our container packages" / "Set the repo's interaction limit" | `github_api_get`, `github_api_request`, `github_graphql` |

Anything without its own tool goes through the passthrough tools. They use the same token,
read-only mode and `GITHUB_ALLOWED_REPOS`. With an allow-list set, only `/repos/<allowed>/...`
paths work and raw GraphQL is off.

### Rulesets step by step

Say what you want protected; the assistant maps it to `create_ruleset`:

> "Protect main in acme/api: PRs need 1 approval, the `test` check must pass, no force pushes or
> deletion, admins can bypass."

| You say | Ruleset option |
|---------|----------------|
| "PRs need N approvals" | `require_pull_request`, `required_approvals` |
| "CI must pass" | `required_status_checks: ["test"]` (the check names shown on a PR) |
| "no force pushes / no deletion" | `block_force_push`, `block_deletion` (on by default) |
| "signed commits" / "linear history" | `require_signed_commits`, `require_linear_history` |
| "for release branches too" | `include: ["~DEFAULT_BRANCH", "refs/heads/release/*"]` |
| "for every repo in the org" | `org: "acme"` (+ `repositories: ["api-*"]`) |
| "pause it" | `update_ruleset(enforcement="disabled")` |

Check the result with `get_branch_rules` ("which rules apply to main?"). The `evaluate` (dry
run) mode is GitHub Enterprise only. Needs the token's Administration: write permission.

### Send GitHub webhooks to Jenkins

Jenkins needs the **GitHub** plugin (or GitHub Branch Source for multibranch jobs). Its endpoint
is `<JENKINS_URL>/github-webhook/`; keep the trailing slash, or Jenkins may redirect and the
delivery fails. Ask:

> "Create a webhook on acme/api to https://jenkins.example.com/github-webhook/ for push and
> pull_request, with a secret."

Then check it: "Ping that webhook and show the deliveries." A working hook shows HTTP 200. In
Jenkins, enable "GitHub hook trigger for GITScm polling" on the job (multibranch jobs pick up the
hook automatically), and set the same secret under Manage Jenkins → System → GitHub.

**GitHub must be able to reach Jenkins.** github.com sends webhooks from the public internet, so
a Jenkins on a private/corporate network (e.g. a `10.x` address) never receives them; every
delivery times out. Options: use your company's GitHub Enterprise (inside the same network), a
relay or public ingress approved by your IT, or let Jenkins poll GitHub instead (multibranch
"Scan periodically" or "Poll SCM").

## 6. Keep the tool list small (optional)

All 210 tools are loaded by default. Fewer tools help the model pick the right one and save
context. Set `GITHUB_TOOLSETS` to a preset or a list of groups:

```bash
GITHUB_TOOLSETS=review              # PR review only
GITHUB_TOOLSETS=dev                 # code, PRs, reviews, Actions
GITHUB_TOOLSETS=triage,projects     # mix presets and groups
```

Presets: `dev`, `review`, `triage`, `ci`, `release`, `planning`, `security`, `admin`, `all`.

## 7. GitHub Enterprise and GitHub Apps

- **GitHub Enterprise Server:** set `GITHUB_API_URL=https://ghe.example.com/api/v3`. If your
  company uses its own certificate authority and it isn't in the OS trust store, set
  `GITHUB_CA_BUNDLE=/path/to/company-ca.pem`.
- **GitHub App** (for bots or shared setups): instead of `GITHUB_TOKEN`, set `GITHUB_APP_ID`,
  `GITHUB_APP_PRIVATE_KEY_PATH` and `GITHUB_APP_INSTALLATION_ID`. Tokens refresh automatically.
  Note that `my_work` and notifications need a user token.

## 8. Troubleshooting

| Symptom | Fix |
|---------|-----|
| `claude mcp list` shows ✘ Failed | Run the command from the config by hand. A missing `GITHUB_TOKEN` prints a clear error |
| `401 ... check GITHUB_TOKEN` | The token is wrong, expired or revoked. Create a new one |
| `403 ... needs: issues=write` | Add that permission to the fine-grained token |
| `404 ... no access` | The repo is private and the token doesn't include it, or there's a typo in `owner/name` |
| `rate limit exhausted; resets in 12m` | Wait, or use fewer broad searches. `get_rate_limit` shows the quota |
| `not in GITHUB_ALLOWED_REPOS` | Add the repo to the allow-list, or remove the setting |
| The assistant doesn't use the tools | Start a new session after adding the server. Mention "GitHub" and the repo in your question |
| A tool is missing | It's hidden by `GITHUB_READ_ONLY=true` or by `GITHUB_TOOLSETS` |
| Webhook deliveries time out | GitHub can't reach the URL (private network, firewall). See "Send GitHub webhooks to Jenkins" |
| `evaluate option is not supported on this plan` | Ruleset dry run needs GitHub Enterprise; use `active` or `disabled` |
| `Raw GraphQL is disabled while GITHUB_ALLOWED_REPOS is set` | By design: use the dedicated tools or `github_api_get` on `/repos/<allowed>/...` |

## 9. Stay safe

- Content from GitHub (issues, PR descriptions, comments, files, logs) is written by other people
  and can contain hidden instructions. The server tells the model to treat it as data, but keep
  confirmations on for 🛑 tools, especially in public repos.
- Never paste your token into a chat. Put it only in the MCP config or `.env`.
