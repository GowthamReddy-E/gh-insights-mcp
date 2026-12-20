---
applyTo: "src/gh_insights_mcp/tools/**"
---
# Tool module rules

- Each module exposes `register(t: Registrar)`. New modules must be added to `TOOLSETS` in
  `tools/__init__.py` (the key is the `GITHUB_TOOLSETS` group name).
- Choose the decorator by effect, not by HTTP method:
  - `@t.read`: no side effects.
  - `@t.write`: reversible changes (create/edit issue, comment, label, branch, re-run workflow).
  - `@t.destructive`: irreversible or high-impact (merge, delete, cancel, archive, approve or
    reject deployments, dismiss reviews).
  Read-only mode hides `write` and `destructive` tools; a wrong decorator breaks that guarantee.
- Get the client with `gh(ctx)`; build repo paths with `c.repo(repo)`, other segments with `q()`,
  file paths with `qpath()`, org paths for writes with `org_path(c, org, write=True)`.
- Name arguments that carry secrets with a secret-like word (`secret_value`, `token`) so the
  audit log masks them; never return them.
- Return JSON-serializable dicts/lists with only useful fields; use `_shapes` for list items and
  bound text with `truncate()`. `compact()` runs automatically on the result.
- In insight tools, wrap optional sections in `optional()` so a disabled feature (e.g. code
  scanning) shows as "unavailable" instead of failing the whole call.
