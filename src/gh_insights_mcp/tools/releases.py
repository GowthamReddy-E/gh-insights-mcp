"""Releases: list/read, generated release notes, create (draft by default), update, publish,
delete."""

from __future__ import annotations

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError, q
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import Registrar, body_text, clamp, gh


def register(t: Registrar) -> None:
    @t.read
    async def list_releases(ctx: Context, repo: str, limit: int = 20) -> list[dict]:
        """Releases (incl. drafts if you have push access), newest first."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/releases", limit=clamp(limit, 1, 300))
        return [S.release(r) for r in items]

    @t.read
    async def get_release(ctx: Context, repo: str, tag: str = "", release_id: int = 0,
                          max_body_chars: int = 10_000) -> dict:
        """A release with its notes and assets: by `tag`, by `release_id`, or the latest
        published release when both are empty."""
        c = gh(ctx)
        base = c.repo(repo)
        if release_id:
            r = await c.get_json(f"{base}/releases/{int(release_id)}")
        elif tag:
            r = await c.get_json(f"{base}/releases/tags/{q(tag)}")
        else:
            r = await c.get_json(f"{base}/releases/latest")
        out = S.release(r)
        out["target"] = r.get("target_commitish")
        out["body"] = body_text(r.get("body") or "", max_body_chars)
        return out

    @t.read
    async def generate_release_notes(ctx: Context, repo: str, tag: str, previous_tag: str = "",
                                     target: str = "") -> dict:
        """Preview GitHub's auto-generated release notes for `tag` (does not create anything).
        `previous_tag` defaults to the latest release; `target` is the branch/sha if the tag
        doesn't exist yet."""
        c = gh(ctx)
        body: dict = {"tag_name": tag}
        if previous_tag:
            body["previous_tag_name"] = previous_tag
        if target:
            body["target_commitish"] = target
        r = await c.post(f"{c.repo(repo)}/releases/generate-notes", body)
        return {"name": r.get("name"), "body": r.get("body")}

    @t.write
    async def create_release(ctx: Context, repo: str, tag: str, name: str = "", body: str = "",
                             target: str = "", draft: bool = True, prerelease: bool = False,
                             generate_notes: bool = False, make_latest: bool = True) -> dict:
        """Create a release (a DRAFT by default; publish with update_release draft=false). The
        tag is created from `target` (branch/sha) if it doesn't exist. `generate_notes` fills in
        GitHub's auto-generated notes."""
        c = gh(ctx)
        data: dict = {"tag_name": tag, "name": name or tag, "body": body, "draft": draft,
                      "prerelease": prerelease, "generate_release_notes": generate_notes,
                      "make_latest": "true" if make_latest else "false"}
        if target:
            data["target_commitish"] = target
        return S.release(await c.post(f"{c.repo(repo)}/releases", data))

    @t.write
    async def update_release(ctx: Context, repo: str, release_id: int, name: str | None = None,
                             body: str | None = None, draft: bool | None = None,
                             prerelease: bool | None = None, tag: str | None = None) -> dict:
        """Edit a release; draft=false publishes a draft."""
        c = gh(ctx)
        data = {k: v for k, v in {"name": name, "body": body, "draft": draft,
                                  "prerelease": prerelease, "tag_name": tag}.items()
                if v is not None}
        if not data:
            raise GitHubError("Nothing to update: pass at least one field.")
        return S.release(await c.patch(f"{c.repo(repo)}/releases/{int(release_id)}", data))

    @t.destructive
    async def delete_release(ctx: Context, repo: str, release_id: int) -> str:
        """Delete a release (the git tag stays; use delete_tag to remove it)."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/releases/{int(release_id)}")
        return f"Deleted release {release_id}"
