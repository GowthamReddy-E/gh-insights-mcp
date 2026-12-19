"""Code tools: files and directories, repo tree, code search, commits, compare, blame, checks on a
commit, and writing files (single file or multi-file commits)."""

from __future__ import annotations

import base64
import fnmatch

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError, qpath
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import (
    MAX_TEXT_CHARS,
    Registrar,
    clamp,
    decode_content,
    gather_limited,
    gh,
    pick,
    truncate,
)


async def commit_checks(ctx: Context, repo: str, ref: str, limit: int = 100) -> dict:
    """Check runs (GitHub Actions and apps) + legacy commit statuses for a ref, with an overall
    state: failure > pending > success."""
    c = gh(ctx)
    base = c.repo(repo)
    runs, status = await gather_limited([
        c.paginate(f"{base}/commits/{qpath(ref)}/check-runs", limit=limit, item_key="check_runs",
                   filter="latest"),
        c.get_json(f"{base}/commits/{qpath(ref)}/status"),
    ])
    checks = [S.check_run(r) for r in runs[0]]
    truncated = runs[1]
    statuses = [pick(s, "context", "state", "description", "target_url")
                for s in status.get("statuses") or []]
    bad = {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}
    failing = [x["name"] for x in checks if x.get("conclusion") in bad]
    failing += [s["context"] for s in statuses if s.get("state") in ("failure", "error")]
    pending = [x["name"] for x in checks if x.get("status") != "completed"]
    pending += [s["context"] for s in statuses if s.get("state") == "pending"]
    state = "failure" if failing else "pending" if pending else (
        "success" if checks or statuses else "none")
    green = {"success", "skipped", "neutral"}
    counts: dict[str, int] = {}
    for x in checks:
        key = x.get("conclusion") or x.get("status") or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return {"state": state, "failing": failing, "pending": pending,
            "total": len(checks) + len(statuses), "truncated": truncated,
            "check_runs_by_conclusion": counts,
            # full details only where they matter; green checks are just names
            "check_runs": [x for x in checks if x.get("conclusion") not in green],
            "passed": [x["name"] for x in checks if x.get("conclusion") in green],
            "statuses": statuses}


def register(t: Registrar) -> None:
    @t.read
    async def get_file_contents(
        ctx: Context, repo: str, path: str, ref: str = "", start_line: int = 0,
        end_line: int = 0, max_chars: int = MAX_TEXT_CHARS,
    ) -> dict:
        """Read a text file. Use `start_line`/`end_line` (1-based, inclusive) for a slice of a big
        file; output is capped at `max_chars`. `ref` = branch, tag or sha (default branch when
        empty). For a directory, use list_directory."""
        c = gh(ctx)
        item = await c.get_json(f"{c.repo(repo)}/contents/{qpath(path)}", ref=ref or None)
        if isinstance(item, list):
            raise GitHubError(f"{path!r} is a directory; use list_directory.")
        if item.get("type") != "file":
            return pick(item, "type", "path", "target", "submodule_git_url")
        if item.get("content") in (None, "") and item.get("size", 0) > 0:
            raw = await c.get_text(f"{c.repo(repo)}/contents/{qpath(path)}",
                                   accept="application/vnd.github.raw", ref=ref or None)
        else:
            raw = decode_content(item)
        lines = raw.splitlines()
        if start_line or end_line:
            lo = max(1, start_line or 1)
            hi = min(len(lines), end_line or len(lines))
            text = "\n".join(f"{i}: {lines[i - 1]}" for i in range(lo, hi + 1))
        else:
            text = raw
        return {"path": item.get("path"), "sha": item.get("sha"), "size": item.get("size"),
                "total_lines": len(lines), "content": truncate(text, max_chars)}

    @t.read
    async def list_directory(ctx: Context, repo: str, path: str = "", ref: str = "") -> list[dict]:
        """List a directory (repo root when `path` is empty): name, type (file/dir/symlink/
        submodule) and size."""
        c = gh(ctx)
        data = await c.get_json(f"{c.repo(repo)}/contents/{qpath(path)}", ref=ref or None)
        if isinstance(data, dict):
            raise GitHubError(f"{path!r} is a file; use get_file_contents.")
        return [pick(x, "name", "type", "size") for x in data]

    @t.read
    async def get_tree(ctx: Context, repo: str, ref: str = "", path_prefix: str = "",
                       pattern: str = "", limit: int = 500) -> dict:
        """All file paths in the repo (recursive), optionally filtered by `path_prefix`
        ('src/') and a glob `pattern` ('*.py', '**/Dockerfile'). Good for getting an overview of
        a codebase in one call."""
        c = gh(ctx)
        base = c.repo(repo)
        if not ref:
            ref = (await c.get_json(base))["default_branch"]
        tree = await c.get_json(f"{base}/git/trees/{qpath(ref)}", recursive="1")
        files = [x for x in tree.get("tree", []) if x.get("type") == "blob"]
        if path_prefix:
            files = [x for x in files if x["path"].startswith(path_prefix.strip("/") + "/")
                     or x["path"] == path_prefix.strip("/")]
        if pattern:
            pat = pattern.removeprefix("**/")
            files = [x for x in files if fnmatch.fnmatch(x["path"], pattern)
                     or fnmatch.fnmatch(x["path"].rsplit("/", 1)[-1], pat)]
        limit = clamp(limit, 1, 5000)
        return {"ref": ref, "count": len(files), "truncated": len(files) > limit or
                bool(tree.get("truncated")),
                "paths": [x["path"] for x in files[:limit]]}

    @t.read
    async def get_readme(ctx: Context, repo: str, ref: str = "",
                         max_chars: int = MAX_TEXT_CHARS) -> dict:
        """The repository README (rendered as raw markdown)."""
        c = gh(ctx)
        item = await c.get_json(f"{c.repo(repo)}/readme", ref=ref or None)
        return {"path": item.get("path"), "content": truncate(decode_content(item), max_chars)}

    @t.read
    async def search_code(ctx: Context, query: str, limit: int = 20) -> dict:
        """Search code with GitHub code-search syntax, e.g. 'useEffect repo:owner/app',
        'org:my-org path:**/*.tf aws_s3_bucket', 'filename:Dockerfile FROM node'. Returns paths
        and matching fragments."""
        data = await gh(ctx).get_json("/search/code", q=query, per_page=clamp(limit),
                                      accept="application/vnd.github.text-match+json")
        items = []
        for x in data.get("items", []):
            items.append({
                "repo": (x.get("repository") or {}).get("full_name"), "path": x.get("path"),
                "html_url": x.get("html_url"),
                "fragments": [m.get("fragment", "")[:300] for m in x.get("text_matches") or []][:3],
            })
        return {"total_count": data.get("total_count"), "items": items}

    @t.read
    async def list_commits(ctx: Context, repo: str, ref: str = "", path: str = "",
                           author: str = "", since: str = "", until: str = "",
                           limit: int = 30) -> dict:
        """Commit history of a branch/sha (default branch when empty), optionally only commits
        touching `path`, by `author` (login or email), or in a time window (ISO 8601)."""
        c = gh(ctx)
        params = {"sha": ref or None, "path": path or None, "author": author or None,
                  "since": since or None, "until": until or None}
        items, more = await c.paginate(f"{c.repo(repo)}/commits", limit=clamp(limit, 1, 300),
                                       **params)
        return {"count": len(items), "truncated": more, "commits": [S.commit(x) for x in items]}

    @t.read
    async def get_commit(ctx: Context, repo: str, sha: str, include_patch: bool = True,
                         max_patch_chars: int = 2000) -> dict:
        """One commit: full message, author, stats and changed files (with diff hunks, each
        truncated to `max_patch_chars`)."""
        c = gh(ctx)
        x = await c.get_json(f"{c.repo(repo)}/commits/{qpath(sha)}")
        info = x.get("commit") or {}
        files = []
        for f in x.get("files") or []:
            row = pick(f, "filename", "status", "additions", "deletions", "previous_filename")
            if include_patch and f.get("patch"):
                row["patch"] = truncate(f["patch"], max_patch_chars)
            files.append(row)
        return {"sha": x.get("sha"), "message": info.get("message"),
                "author": S.login(x.get("author")) or (info.get("author") or {}).get("name"),
                "date": (info.get("author") or {}).get("date"),
                "parents": [p["sha"][:12] for p in x.get("parents") or []],
                "stats": x.get("stats"), "files": files, "html_url": x.get("html_url")}

    @t.read
    async def compare_refs(ctx: Context, repo: str, base: str, head: str,
                           include_patch: bool = False, max_patch_chars: int = 1500,
                           limit_commits: int = 50) -> dict:
        """What changed between two refs (branches, tags or shas): ahead/behind counts,
        commits and changed files. Example: base='v1.2.0', head='main'."""
        c = gh(ctx)
        x = await c.get_json(f"{c.repo(repo)}/compare/{qpath(base)}...{qpath(head)}")
        files = []
        for f in x.get("files") or []:
            row = pick(f, "filename", "status", "additions", "deletions")
            if include_patch and f.get("patch"):
                row["patch"] = truncate(f["patch"], max_patch_chars)
            files.append(row)
        commits = x.get("commits") or []
        return {"status": x.get("status"), "ahead_by": x.get("ahead_by"),
                "behind_by": x.get("behind_by"), "total_commits": x.get("total_commits"),
                "commits": [S.commit(cm) for cm in commits[-clamp(limit_commits, 1, 250):]],
                "files_changed": len(files), "files": files[:300],
                "html_url": x.get("html_url")}

    @t.read
    async def search_commits(ctx: Context, query: str, limit: int = 20) -> dict:
        """Search commits across GitHub, e.g. 'fix memory leak repo:owner/name',
        'author:jane org:my-org committer-date:>2026-01-01'."""
        data = await gh(ctx).get_json("/search/commits", q=query, per_page=clamp(limit))
        return {"total_count": data.get("total_count"), "items": [
            {**S.commit(x), "repo": (x.get("repository") or {}).get("full_name")}
            for x in data.get("items", [])]}

    @t.read
    async def get_blame(ctx: Context, repo: str, path: str, ref: str = "", start_line: int = 1,
                        end_line: int = 0) -> dict:
        """Who last changed each line range of a file (git blame), with commit and date.
        Limit to a range with `start_line`/`end_line`."""
        c = gh(ctx)
        owner, name = c.repo(repo).removeprefix("/repos/").split("/")
        if not ref:
            ref = (await c.get_json(c.repo(repo)))["default_branch"]
        query = """query($owner:String!,$name:String!,$ref:String!,$path:String!){
          repository(owner:$owner,name:$name){object(expression:$ref){... on Commit{
            blame(path:$path){ranges{startingLine endingLine age
              commit{oid committedDate messageHeadline author{name user{login}}}}}}}}}"""
        data = await c.graphql(query, {"owner": owner, "name": name, "ref": ref, "path": path})
        obj = ((data.get("repository") or {}).get("object") or {})
        if not obj.get("blame"):
            raise GitHubError(f"No blame for {path!r} at {ref!r} (file or ref not found).")
        out = []
        for r in obj["blame"]["ranges"]:
            if r["endingLine"] < start_line or (end_line and r["startingLine"] > end_line):
                continue
            cm = r["commit"]
            out.append({"lines": f"{r['startingLine']}-{r['endingLine']}",
                        "sha": cm["oid"][:12], "date": cm["committedDate"],
                        "author": ((cm.get("author") or {}).get("user") or {}).get("login")
                        or (cm.get("author") or {}).get("name"),
                        "message": cm["messageHeadline"]})
        return {"path": path, "ref": ref, "ranges": out[:300]}

    @t.read
    async def get_commit_checks(ctx: Context, repo: str, ref: str) -> dict:
        """CI status of a commit/branch/tag: overall state, failing and pending checks, every
        check run (Actions + apps) and legacy commit status."""
        return await commit_checks(ctx, repo, ref)

    @t.write
    async def create_or_update_file(ctx: Context, repo: str, path: str, content: str,
                                    message: str, branch: str = "", sha: str = "") -> dict:
        """Create or overwrite one file in a single commit. For an existing file the current blob
        `sha` is looked up automatically when not given. For several files use push_files."""
        c = gh(ctx)
        url = f"{c.repo(repo)}/contents/{qpath(path)}"
        if not sha:
            try:
                cur = await c.get_json(url, cache=False, ref=branch or None)
                sha = cur.get("sha", "") if isinstance(cur, dict) else ""
            except GitHubError as e:
                if e.status != 404:
                    raise
        body = {"message": message, "content": base64.b64encode(content.encode()).decode()}
        if branch:
            body["branch"] = branch
        if sha:
            body["sha"] = sha
        r = await c.put(url, body)
        return {"path": path, "commit": (r.get("commit") or {}).get("sha"),
                "created": not sha, "html_url": (r.get("content") or {}).get("html_url")}

    @t.write
    async def push_files(ctx: Context, repo: str, branch: str, files: dict[str, str],
                         message: str, delete_paths: list[str] | None = None) -> dict:
        """Commit several files at once (one commit) to an existing `branch`. `files` maps path
        -> new full content; `delete_paths` removes files in the same commit."""
        c = gh(ctx)
        base = c.repo(repo)
        if not files and not delete_paths:
            raise GitHubError("Nothing to commit.")
        ref = await c.get_json(f"{base}/git/ref/heads/{qpath(branch)}", cache=False)
        head_sha = ref["object"]["sha"]
        head = await c.get_json(f"{base}/git/commits/{head_sha}", cache=False)
        blobs = await gather_limited(
            c.post(f"{base}/git/blobs", {"content": text, "encoding": "utf-8"})
            for text in files.values())
        for p in [*files, *(delete_paths or [])]:
            qpath(p)  # rejects '..' segments
        tree = [{"path": p.strip("/"), "mode": "100644", "type": "blob",
                 "sha": b["sha"]} for p, b in zip(files, blobs, strict=True)]
        tree += [{"path": p.strip("/"), "mode": "100644", "type": "blob", "sha": None}
                 for p in delete_paths or []]
        new_tree = await c.post(f"{base}/git/trees", {"base_tree": head["tree"]["sha"],
                                                      "tree": tree})
        commit = await c.post(f"{base}/git/commits", {"message": message,
                                                      "tree": new_tree["sha"],
                                                      "parents": [head_sha]})
        await c.patch(f"{base}/git/refs/heads/{qpath(branch)}", {"sha": commit["sha"]})
        return {"branch": branch, "commit": commit["sha"], "changed": list(files),
                "deleted": delete_paths or [], "html_url": commit.get("html_url")}

    @t.destructive
    async def delete_file(ctx: Context, repo: str, path: str, message: str,
                          branch: str = "") -> dict:
        """Delete one file in a new commit."""
        c = gh(ctx)
        url = f"{c.repo(repo)}/contents/{qpath(path)}"
        cur = await c.get_json(url, cache=False, ref=branch or None)
        if isinstance(cur, list):
            raise GitHubError(f"{path!r} is a directory.")
        body = {"message": message, "sha": cur["sha"]}
        if branch:
            body["branch"] = branch
        r = await c.delete(url, body)
        return {"deleted": path, "commit": (r.get("commit") or {}).get("sha")}

