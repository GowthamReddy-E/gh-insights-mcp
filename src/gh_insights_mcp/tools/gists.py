"""Gists: list, read, create, update, delete."""

from __future__ import annotations

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError, q
from gh_insights_mcp.tools._common import Registrar, clamp, gh, pick, truncate


def _slim(g: dict) -> dict:
    out = pick(g, "id", "description", "public", "created_at", "updated_at", "html_url")
    out["files"] = list((g.get("files") or {}).keys())
    out["owner"] = (g.get("owner") or {}).get("login")
    return out


def register(t: Registrar) -> None:
    @t.read
    async def list_gists(ctx: Context, username: str = "", limit: int = 30) -> list[dict]:
        """Gists of a user, or your own (incl. secret ones) when empty."""
        c = gh(ctx)
        path = f"/users/{c.owner(username)}/gists" if username else "/gists"
        items, _ = await c.paginate(path, limit=clamp(limit, 1, 300))
        return [_slim(g) for g in items]

    @t.read
    async def get_gist(ctx: Context, gist_id: str, max_chars_per_file: int = 10_000) -> dict:
        """A gist with the contents of its files."""
        c = gh(ctx)
        g = await c.get_json(f"/gists/{q(gist_id)}")
        out = _slim(g)
        out["files"] = {name: {"language": f.get("language"), "size": f.get("size"),
                               "content": truncate(f.get("content") or "", max_chars_per_file)}
                        for name, f in (g.get("files") or {}).items()}
        return out

    @t.write
    async def create_gist(ctx: Context, files: dict[str, str], description: str = "",
                          public: bool = False) -> dict:
        """Create a gist (secret by default). `files` maps file name -> content."""
        if not files:
            raise GitHubError("Pass at least one file.")
        g = await gh(ctx).post("/gists", {
            "description": description, "public": public,
            "files": {n: {"content": body} for n, body in files.items()}})
        return _slim(g)

    @t.write
    async def update_gist(ctx: Context, gist_id: str, files: dict[str, str] | None = None,
                          delete_files: list[str] | None = None,
                          description: str | None = None) -> dict:
        """Change gist files (name -> new content), delete files, or edit the description."""
        data: dict = {}
        if description is not None:
            data["description"] = description
        fs: dict = {n: {"content": body} for n, body in (files or {}).items()}
        fs.update({n: None for n in delete_files or []})
        if fs:
            data["files"] = fs
        if not data:
            raise GitHubError("Nothing to update.")
        return _slim(await gh(ctx).patch(f"/gists/{q(gist_id)}", data))

    @t.destructive
    async def delete_gist(ctx: Context, gist_id: str) -> str:
        """Delete a gist."""
        await gh(ctx).delete(f"/gists/{q(gist_id)}")
        return f"Deleted gist {gist_id}"
