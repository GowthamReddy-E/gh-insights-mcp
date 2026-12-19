"""GitHub Actions: workflows, runs, jobs, logs, artifacts, re-run/dispatch/cancel, wait, enable/
disable, secrets (names only) and variables, caches, self-hosted runners."""

from __future__ import annotations

import asyncio
import datetime as dt
import fnmatch
import io
import re
import time
import zipfile
from typing import Literal

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError, q
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import (
    DEFAULT_POLL_SECONDS,
    MAX_WAIT_SECONDS,
    MIN_POLL_SECONDS,
    Registrar,
    clamp,
    error_excerpt,
    gh,
    pick,
    report,
    strip_timestamps,
    truncate,
)

MAX_ARTIFACT_BYTES = 20 * 1024 * 1024
TEXT_EXT = (".txt", ".log", ".json", ".xml", ".md", ".csv", ".html", ".yml", ".yaml", ".out",
            ".junit", ".sarif", ".tap")


def workflow_ref(workflow: str | int) -> str:
    """Workflow id or file name ('ci.yml', '.github/workflows/ci.yml') -> URL segment."""
    w = str(workflow).strip()
    return q(w.rsplit("/", 1)[-1])


async def job_log_lines(ctx: Context, repo: str, job_id: int) -> list[str]:
    c = gh(ctx)
    text = await c.get_text(f"{c.repo(repo)}/actions/jobs/{int(job_id)}/logs")
    return strip_timestamps(text)


async def wait_run(ctx: Context, repo: str, run_id: int, timeout_seconds: float,
                   poll_seconds: float | None) -> dict:
    c = gh(ctx)
    timeout = max(0.0, min(float(timeout_seconds), MAX_WAIT_SECONDS))
    poll = max(MIN_POLL_SECONDS, DEFAULT_POLL_SECONDS if poll_seconds is None else poll_seconds)
    start = time.monotonic()
    while True:
        r = await c.get_json(f"{c.repo(repo)}/actions/runs/{int(run_id)}", cache=False)
        waited = round(time.monotonic() - start)
        if r.get("status") == "completed":
            return {"state": "completed", **S.run(r), "waited_s": waited}
        if waited >= timeout:
            return {"state": r.get("status"), "timed_out": True, **S.run(r), "waited_s": waited}
        await report(ctx, waited, timeout or None, f"Run {run_id}: {r.get('status')}")
        await asyncio.sleep(poll)


def register(t: Registrar) -> None:
    @t.read
    async def list_workflows(ctx: Context, repo: str) -> list[dict]:
        """Workflows defined in a repo: id, name, file path and state (active/disabled)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/actions/workflows", limit=300,
                                    item_key="workflows")
        return [pick(w, "id", "name", "path", "state", "html_url") for w in items]

    @t.read
    async def list_workflow_runs(
        ctx: Context, repo: str, workflow: str = "", branch: str = "",
        status: Literal["", "completed", "in_progress", "queued", "failure", "success",
                        "cancelled", "action_required", "waiting", "skipped"] = "",
        event: str = "", actor: str = "", head_sha: str = "", created: str = "",
        limit: int = 20,
    ) -> dict:
        """Recent workflow runs, newest first. Filter by `workflow` (id or file name like
        'ci.yml'), branch, status/conclusion, event (push, pull_request, schedule,
        workflow_dispatch...), actor, head sha or `created` ('>=2026-12-01')."""
        c = gh(ctx)
        base = c.repo(repo)
        path = (f"{base}/actions/workflows/{workflow_ref(workflow)}/runs" if workflow
                else f"{base}/actions/runs")
        items, more = await c.paginate(
            path, limit=clamp(limit, 1, 300), item_key="workflow_runs", branch=branch or None,
            status=status or None, event=event or None, actor=actor or None,
            head_sha=head_sha or None, created=created or None)
        return {"count": len(items), "truncated": more, "runs": [S.run(r) for r in items]}

    @t.read
    async def get_workflow_run(ctx: Context, repo: str, run_id: int) -> dict:
        """One workflow run with its jobs (and failed steps). For 'why did it fail' use
        analyze_workflow_failure."""
        c = gh(ctx)
        base = c.repo(repo)
        r = await c.get_json(f"{base}/actions/runs/{int(run_id)}")
        jobs, _ = await c.paginate(f"{base}/actions/runs/{int(run_id)}/jobs", limit=100,
                                   item_key="jobs")
        out = S.run(r)
        out.update(pick(r, "path", "run_started_at"))
        if r.get("pull_requests"):
            out["pull_requests"] = [p.get("number") for p in r["pull_requests"]]
        out["jobs"] = [S.job(j) for j in jobs]
        return out

    @t.read
    async def list_run_jobs(ctx: Context, repo: str, run_id: int,
                            filter: Literal["latest", "all"] = "latest") -> list[dict]:
        """Jobs of a run with every step's status (all attempts with filter='all')."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/actions/runs/{int(run_id)}/jobs",
                                    limit=300, item_key="jobs", filter=filter)
        out = []
        for j in items:
            row = S.job(j)
            row["steps"] = [pick(s, "number", "name", "status", "conclusion")
                            for s in j.get("steps") or []]
            out.append(row)
        return out

    @t.read
    async def get_job_log(
        ctx: Context, repo: str, job_id: int,
        mode: Literal["errors", "tail", "head", "grep", "full"] = "errors",
        pattern: str = "", lines: int = 200, context_lines: int = 3, max_chars: int = 20_000,
    ) -> dict:
        """Log of one Actions job. mode='errors' (default) returns the blocks around error
        lines; 'tail'/'head' the last/first `lines`; 'grep' lines matching regex `pattern`
        with context; 'full' everything up to `max_chars`."""
        all_lines = await job_log_lines(ctx, repo, job_id)
        out: dict = {"total_lines": len(all_lines)}
        if mode == "errors":
            blocks = error_excerpt(all_lines, context=context_lines, max_chars=max_chars)
            out["blocks"] = blocks or [{"line": max(1, len(all_lines) - 40),
                                        "text": "\n".join(all_lines[-40:])}]
        elif mode == "grep":
            try:
                rx = re.compile(pattern, re.IGNORECASE)
            except re.error as e:
                raise GitHubError(f"Invalid regex {pattern!r}: {e}") from e
            matches, used = [], 0
            for i, ln in enumerate(all_lines):
                if rx.search(ln):
                    lo, hi = max(0, i - context_lines), min(len(all_lines), i + context_lines + 1)
                    text = "\n".join(all_lines[lo:hi])
                    matches.append({"line": i + 1, "text": text})
                    used += len(text)
                    if used > max_chars or len(matches) >= 50:
                        break
            out["matches"] = matches
        else:
            n = clamp(lines, 1, 5000)
            sel = {"tail": all_lines[-n:], "head": all_lines[:n], "full": all_lines}[mode]
            out["text"] = truncate("\n".join(sel), max_chars, tail=mode != "head")
        return out

    @t.read
    async def list_run_artifacts(ctx: Context, repo: str, run_id: int) -> list[dict]:
        """Artifacts uploaded by a run (name, size, expiry)."""
        c = gh(ctx)
        items, _ = await c.paginate(f"{c.repo(repo)}/actions/runs/{int(run_id)}/artifacts",
                                    limit=100, item_key="artifacts")
        return [pick(a, "id", "name", "size_in_bytes", "expired", "expires_at") for a in items]

    @t.read
    async def get_artifact(ctx: Context, repo: str, artifact_id: int, read_files: str = "",
                           max_chars_per_file: int = 8000) -> dict:
        """Download an artifact (zip, max 20 MB) and list its files. Text files matching
        `read_files` (comma-separated globs, e.g. '*.xml,report/*.txt') are returned."""
        c = gh(ctx)
        data = await c.get_bytes(f"{c.repo(repo)}/actions/artifacts/{int(artifact_id)}/zip",
                                 max_bytes=MAX_ARTIFACT_BYTES)
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as e:
            raise GitHubError("Artifact is not a valid zip file.") from e
        globs = [g.strip() for g in read_files.split(",") if g.strip()]
        files, contents = [], {}
        for info in zf.infolist()[:1000]:
            files.append({"name": info.filename, "size": info.file_size})
            if (globs and any(fnmatch.fnmatch(info.filename, g) for g in globs)
                    and info.filename.lower().endswith(TEXT_EXT) and len(contents) < 20
                    and info.file_size < 5_000_000):
                raw = zf.read(info).decode("utf-8", "replace")
                contents[info.filename] = truncate(raw, max_chars_per_file)
        return {"files": files, "contents": contents}

    @t.read
    async def list_actions_secrets(ctx: Context, repo: str, environment: str = "") -> list[dict]:
        """Names (never values) of Actions secrets for a repo or one of its environments."""
        c = gh(ctx)
        base = c.repo(repo)
        path = (f"{base}/environments/{q(environment)}/secrets" if environment
                else f"{base}/actions/secrets")
        items, _ = await c.paginate(path, limit=300, item_key="secrets")
        return [pick(s, "name", "updated_at") for s in items]

    @t.read
    async def list_actions_variables(ctx: Context, repo: str, environment: str = ""
                                     ) -> list[dict]:
        """Actions configuration variables (names and values) for a repo or environment."""
        c = gh(ctx)
        base = c.repo(repo)
        path = (f"{base}/environments/{q(environment)}/variables" if environment
                else f"{base}/actions/variables")
        items, _ = await c.paginate(path, limit=300, item_key="variables")
        return [pick(v, "name", "value", "updated_at") for v in items]

    @t.read
    async def list_actions_caches(ctx: Context, repo: str, key_prefix: str = "",
                                  limit: int = 50) -> dict:
        """Actions caches (key, ref, size, last used) and total usage."""
        c = gh(ctx)
        base = c.repo(repo)
        usage = await c.get_json(f"{base}/actions/cache/usage")
        items, more = await c.paginate(f"{base}/actions/caches", limit=clamp(limit, 1, 300),
                                       item_key="actions_caches", key=key_prefix or None,
                                       sort="last_accessed_at")
        return {"usage": pick(usage, "active_caches_count", "active_caches_size_in_bytes"),
                "truncated": more,
                "caches": [pick(x, "id", "key", "ref", "size_in_bytes", "last_accessed_at")
                           for x in items]}

    @t.read
    async def list_runners(ctx: Context, repo: str = "", org: str = "") -> list[dict]:
        """Self-hosted runners of a repo or org: status (online/offline), busy, labels. Needs
        admin access."""
        c = gh(ctx)
        if org:
            path = f"/orgs/{c.owner(org)}/actions/runners"
        elif repo:
            path = f"{c.repo(repo)}/actions/runners"
        else:
            raise GitHubError("Pass repo or org.")
        items, _ = await c.paginate(path, limit=300, item_key="runners")
        return [{"id": r.get("id"), "name": r.get("name"), "os": r.get("os"),
                 "status": r.get("status"), "busy": r.get("busy"),
                 "labels": [x.get("name") for x in r.get("labels") or []]} for r in items]

    @t.read
    async def wait_for_workflow_run(ctx: Context, repo: str, run_id: int,
                                    timeout_seconds: float = 600,
                                    poll_seconds: float | None = None) -> dict:
        """Wait until a run completes (or `timeout_seconds`, max 1800) and return its
        conclusion. Sends progress updates while waiting."""
        return await wait_run(ctx, repo, run_id, timeout_seconds, poll_seconds)

    @t.write
    async def rerun_workflow_run(ctx: Context, repo: str, run_id: int, failed_only: bool = True,
                                 debug_logging: bool = False) -> str:
        """Re-run a workflow run: only the failed jobs (default) or all jobs, optionally with
        debug logging."""
        c = gh(ctx)
        suffix = "rerun-failed-jobs" if failed_only else "rerun"
        await c.post(f"{c.repo(repo)}/actions/runs/{int(run_id)}/{suffix}",
                     {"enable_debug_logging": debug_logging})
        return f"Re-run requested ({'failed jobs' if failed_only else 'all jobs'}) for {run_id}"

    @t.write
    async def rerun_job(ctx: Context, repo: str, job_id: int, debug_logging: bool = False) -> str:
        """Re-run a single job (and the jobs that depend on it)."""
        c = gh(ctx)
        await c.post(f"{c.repo(repo)}/actions/jobs/{int(job_id)}/rerun",
                     {"enable_debug_logging": debug_logging})
        return f"Re-run requested for job {job_id}"

    @t.write
    async def dispatch_workflow(ctx: Context, repo: str, workflow: str, ref: str = "",
                                inputs: dict[str, str] | None = None, wait: bool = False,
                                timeout_seconds: float = 600) -> dict:
        """Start a workflow that has a `workflow_dispatch` trigger on `ref` (default branch when
        empty) with `inputs`. With wait=true, waits for the run to finish and returns its
        conclusion."""
        c = gh(ctx)
        base = c.repo(repo)
        if not ref:
            ref = (await c.get_json(base))["default_branch"]
        started = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=10)
        r = await c.post(f"{base}/actions/workflows/{workflow_ref(workflow)}/dispatches",
                         {"ref": ref, "inputs": inputs or {}, "return_run_details": True})
        run_id = (r or {}).get("workflow_run_id")
        if not run_id:  # older GHES: find the run we just created
            for _ in range(6):
                await asyncio.sleep(MIN_POLL_SECONDS)
                runs, _ = await c.paginate(
                    f"{base}/actions/workflows/{workflow_ref(workflow)}/runs", limit=5,
                    item_key="workflow_runs", event="workflow_dispatch", branch=ref,
                    created=f">={started.strftime('%Y-%m-%dT%H:%M:%SZ')}")
                if runs:
                    run_id = runs[0]["id"]
                    break
        out: dict = {"dispatched": workflow, "ref": ref, "run_id": run_id}
        if wait and run_id:
            out["result"] = await wait_run(ctx, repo, run_id, timeout_seconds, None)
        return out

    @t.write
    async def set_workflow_enabled(ctx: Context, repo: str, workflow: str, enabled: bool) -> str:
        """Enable or disable a workflow (disabled workflows don't trigger)."""
        c = gh(ctx)
        action = "enable" if enabled else "disable"
        await c.put(f"{c.repo(repo)}/actions/workflows/{workflow_ref(workflow)}/{action}")
        return f"Workflow {workflow} {action}d"

    @t.write
    async def set_actions_variable(ctx: Context, repo: str, name: str, value: str,
                                   environment: str = "") -> str:
        """Create or update an Actions configuration variable (not a secret)."""
        c = gh(ctx)
        base = c.repo(repo)
        coll = (f"{base}/environments/{q(environment)}/variables" if environment
                else f"{base}/actions/variables")
        try:
            await c.patch(f"{coll}/{q(name)}", {"name": name, "value": value})
            return f"Updated variable {name}"
        except GitHubError as e:
            if e.status != 404:
                raise
        await c.post(coll, {"name": name, "value": value})
        return f"Created variable {name}"

    @t.destructive
    async def cancel_workflow_run(ctx: Context, repo: str, run_id: int, force: bool = False
                                  ) -> str:
        """Cancel a queued or running workflow run (`force` skips `always()` steps)."""
        c = gh(ctx)
        suffix = "force-cancel" if force else "cancel"
        await c.post(f"{c.repo(repo)}/actions/runs/{int(run_id)}/{suffix}")
        return f"Cancel requested for run {run_id}"

    @t.destructive
    async def delete_workflow_run(ctx: Context, repo: str, run_id: int) -> str:
        """Delete a workflow run and its logs."""
        c = gh(ctx)
        await c.delete(f"{c.repo(repo)}/actions/runs/{int(run_id)}")
        return f"Deleted run {run_id}"

    @t.destructive
    async def delete_actions_cache(ctx: Context, repo: str, cache_id: int = 0, key: str = ""
                                   ) -> str:
        """Delete an Actions cache by id, or every cache with exactly `key`."""
        c = gh(ctx)
        base = c.repo(repo)
        if cache_id:
            await c.delete(f"{base}/actions/caches/{int(cache_id)}")
            return f"Deleted cache {cache_id}"
        if key:
            await c.request("DELETE", f"{base}/actions/caches", params={"key": key})
            return f"Deleted caches with key {key}"
        raise GitHubError("Pass cache_id or key.")

