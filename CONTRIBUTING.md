# Contributing

Thanks for helping improve gh-insights-mcp!

1. Fork and create a branch from `gh-insights-mcp-main` (the default branch): `git checkout -b feat/my-feature`
2. Install dev deps: `python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"`
3. Make changes and add tests under `tests/` (every tool needs one; see `tests/test_smoke.py`)
4. Update the README tool tables if you add or change tools
   (`.venv/bin/python scripts/gen_tool_tables.py`)
5. Run `ruff check .` and `pytest`
6. Open a pull request into `gh-insights-mcp-main` and fill in every section of the PR template

## Adding a tool

```python
@t.read                      # or @t.write / @t.destructive: pick by effect
async def list_things(ctx: Context, repo: str, limit: int = 30) -> list[dict]:
    """One clear sentence the model reads to choose this tool. Mention filters and limits."""
    c = gh(ctx)
    items, _ = await c.paginate(f"{c.repo(repo)}/things", limit=clamp(limit, 1, 300))
    return [pick(x, "id", "name") for x in items]
```

- Expected failures: `raise GitHubError("...")` (other exceptions reach the model as a generic error).
- Keep output small: slim lists, cap text with `truncate()`, parallelise with `gather_limited()`.

Please open an issue first for large changes.
