# Review instructions: gh-insights-mcp (GitHub MCP server)

Python 3.11+ MCP server (official MCP SDK v2, `MCPServer`) exposing the GitHub REST and GraphQL APIs
as tools. Code: `src/gh_insights_mcp/`. Tests: `tests/`. Default branch: `gh-insights-mcp-main`.

## Block the PR (comment as must-fix) if you see
- **Secrets**: real tokens, private keys or private repo names in any file, especially
  `.env.example` (placeholders only). `.env` and `*.pem` must never be committed.
- A tool that changes GitHub registered with `@t.read`. Anything that POSTs/PATCHes/PUTs/DELETEs
  or runs a GraphQL mutation must be `@t.write`; irreversible or high-impact actions (merge,
  delete, cancel, archive, approve deployments, dismiss reviews) must be `@t.destructive`.
  Exception: `generate_release_notes`, a POST that changes nothing. The raw passthrough
  `github_api_request` / `github_graphql_mutation` must stay destructive.
- Org-wide writes not built with `org_path(c, org, write=True)` (it refuses them while
  `GITHUB_ALLOWED_REPOS` is set), or passthrough paths not validated with `api_path()`.
- Secret values (`set_secret`) returned, logged, or sent unencrypted. Arguments holding secrets
  must have a secret-like name (`secret`, `token`, `password`) so the audit log masks them.
- Expected failures raised as plain `Exception`/`ValueError` inside tools. Use `GitHubError`.
- Logging, returning or echoing the token, the `Authorization` header or secret values.
- Repo paths not built with `c.repo()` (skips validation and `GITHUB_ALLOWED_REPOS`), or user
  input put into URLs without `q()` / `qpath()`.
- TLS verification disabled by default.

## Also check
- Clear docstrings: the model reads them to pick a tool. Mention filters, limits, side effects.
- Bounded outputs (`clamp()` on limits, `truncate()` on text, `_shapes` for lists).
- Independent requests run via `gather_limited`, not sequential awaits in a loop.
- Every new tool has a test and a README row with ✏️/🛑 (tests enforce both).
- `ruff` passes (line length 100); Python 3.11 compatible.

## PR conventions
- Conventional commit titles (`feat:`, `fix:`, `docs:` ...). PR description follows the template.
