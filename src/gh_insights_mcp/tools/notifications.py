"""Notifications inbox: list, mark read/done, subscribe/unsubscribe a thread."""

from __future__ import annotations

from mcp.server.mcpserver import Context

from gh_insights_mcp.tools._common import Registrar, clamp, gh


def register(t: Registrar) -> None:
    @t.read
    async def list_notifications(ctx: Context, repo: str = "", all: bool = False,
                                 participating: bool = False, since: str = "",
                                 limit: int = 50) -> dict:
        """Your notifications (unread only unless all=true), optionally for one repo or only
        threads you participate in. `reason` tells why (review_requested, mention, assign,
        ci_activity, ...)."""
        c = gh(ctx)
        path = f"{c.repo(repo)}/notifications" if repo else "/notifications"
        items, more = await c.paginate(
            path, limit=clamp(limit, 1, 300), all="true" if all else None,
            participating="true" if participating else None, since=since or None)
        out = []
        for n in items:
            subj = n.get("subject") or {}
            url = subj.get("url") or ""
            out.append({"id": n.get("id"), "repo": (n.get("repository") or {}).get("full_name"),
                        "type": subj.get("type"), "title": subj.get("title"),
                        "number": url.rsplit("/", 1)[-1] if url[-1:].isdigit() else None,
                        "reason": n.get("reason"), "unread": n.get("unread"),
                        "updated_at": n.get("updated_at")})
        return {"count": len(out), "truncated": more, "notifications": out}

    @t.write
    async def mark_notifications_read(ctx: Context, thread_id: str = "", repo: str = "",
                                      done: bool = False) -> str:
        """Mark one thread (`thread_id`) read, or with done=true mark it done (removes it from
        the inbox). Without thread_id, marks everything (or everything in `repo`) read."""
        c = gh(ctx)
        if thread_id:
            if done:
                await c.delete(f"/notifications/threads/{int(thread_id)}")
                return f"Thread {thread_id} marked done"
            await c.patch(f"/notifications/threads/{int(thread_id)}")
            return f"Thread {thread_id} marked read"
        path = f"{c.repo(repo)}/notifications" if repo else "/notifications"
        await c.put(path, {"read": True})
        return f"All notifications{' in ' + repo if repo else ''} marked read"

    @t.write
    async def set_thread_subscription(ctx: Context, thread_id: str, ignored: bool) -> str:
        """Mute (ignored=true) or unmute a notification thread."""
        c = gh(ctx)
        await c.put(f"/notifications/threads/{int(thread_id)}/subscription", {"ignored": ignored})
        return f"Thread {thread_id} {'muted' if ignored else 'unmuted'}"
