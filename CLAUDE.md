# gh-insights-mcp (GitHub MCP server)

Python 3.11+ MCP server (MCP SDK v2 `MCPServer`, httpx, pydantic-settings) exposing GitHub REST v3
+ GraphQL v4 as 210 tools in 20 groups plus 6 prompts. Default branch: `gh-insights-mcp-main`.
Sibling project with the same architecture: `../Jenkins_mcp`.

## Commands
- Setup: `python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"`
- Test: `.venv/bin/pytest -q`. Lint: `.venv/bin/ruff check .`
- Run (stdio): `.venv/bin/gh-insights-mcp` (reads `GITHUB_*` env vars or `.env`)
- Live check (real GitHub, read-only, token from env/.env): `.venv/bin/python scripts/live_check.py`
  (`LIVE_REPO=owner/name` to change the sample repo; full output in /tmp/gh-insights-live.json)
- Live write check (creates + archives a private sandbox repo, allow-list locked to it):
  `.venv/bin/python scripts/live_write_check.py`
- Live Actions check (public sandbox, workflow runs, deployments, projects, gists, fork; needs
  repo/workflow/project/gist/delete_repo scopes; deletes everything): `scripts/live_actions_check.py`
- Live admin check (public sandbox: rulesets, protection, secrets, environments, webhooks, keys,
  settings, Pages, API passthrough; deleted at the end with delete_repo): `scripts/live_admin_check.py`
- Always pass `encoding="utf-8"` to read_text/write_text/open (Windows CI defaults to cp1252)
- README tool tables: `.venv/bin/python scripts/gen_tool_tables.py` (paste into README)

## Layout
- `src/gh_insights_mcp/server.py`: `create_server(settings)`; `config.py`: settings;
  `client.py`: `GitHubClient` (auth incl. GitHub App, pagination, rate limits, ETag/TTL cache,
  `graphql()`), `GitHubError`, `q()` / `qpath()` URL quoting
- `src/gh_insights_mcp/tools/<group>.py`: `register(t: Registrar)`, tools decorated with
  `@t.read` / `@t.write` / `@t.destructive`; groups and presets in `tools/__init__.py`
- `tools/insights.py`: one-call analysis tools; `prompts.py`: MCP prompts
- `tools/_common.py`: `compact()` runs on every tool's dict/list output; `gather_limited()` for
  parallel requests; `optional()` so one unavailable section doesn't fail an insight tool;
  log helpers `strip_timestamps()` / `error_excerpt()`
- `tools/rulesets.py`: rulesets + branch protection (`build_rules()`); `tools/admin.py`: access,
  webhooks, keys, environments, secrets (`seal()`, PyNaCl), settings; `tools/api.py`: REST/GraphQL
  passthrough (`api_path()` validates paths and the allow-list); `org_path()` in `_common.py`
  refuses org-wide writes while `GITHUB_ALLOWED_REPOS` is set
- `tools/_shapes.py`: slim projections for list outputs (`repo`, `issue`, `pull`, `run`, ...)
- Tests: `tests/test_tools.py` (detailed, asserts request bodies), `tests/test_insights.py`,
  `tests/test_smoke.py` (table of minimal mocks; also fails if any tool has no test),
  `tests/test_admin.py` (rulesets/admin/api), `tests/test_client.py`, `tests/test_config.py`. GitHub is mocked with `respx`.

## Rules
- Pick the decorator by effect: anything that changes GitHub is write or destructive (read-only
  mode relies on it). Irreversible/high-impact (merge, delete, cancel, archive, approve
  deployments) = destructive. Raise `GitHubError` for expected failures so the model sees it.
- Always build repo paths with `c.repo(repo)` (validates `owner/name` and enforces
  `GITHUB_ALLOWED_REPOS`), path segments with `q()`, file paths with `qpath()`.
- Bound outputs (`limit` params via `clamp()`, `truncate()`), use `_shapes` for lists, fan out
  with `gather_limited`, never one request per item in a sequential loop.
- Client methods take the URL path positionally (`get_json(path, /, **params)`), so query params
  may be named `path`.
- Every new tool: a test (detailed or a row in `tests/test_smoke.py::CASES`) + a row in the
  README tool tables (with ✏️/🛑); `test_readme_lists_every_tool_with_markers` enforces it.
- **Secrets:** `.env.example` holds placeholders only; never commit `.env` or `*.pem`. Never
  return secret values. Review `git diff --staged` before committing.
- Commits: conventional (`feat:`, `fix:`, `docs:` ...); body sections Description / Root Cause /
  Test Case, then `Fixes: <user or ticket>`. PRs into `gh-insights-mcp-main` use the PR template.
- Demos: `docs/demo/make_setup_demo.py` generates the README SVGs; rerun it after changing a scene
  or setup step (`tests/test_demo.py` fails on stale SVGs). Usage guide: `docs/USAGE.md`.
