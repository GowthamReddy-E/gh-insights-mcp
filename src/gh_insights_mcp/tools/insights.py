"""Insight tools: answer a whole question in one call instead of many raw API calls.

- analyze_pr                 "Summarise this PR / is it ready to merge / why is CI red?"
- analyze_workflow_failure   "Why did this Actions run fail and what changed since green?"
- list_failing_workflows     "What's red on the default branch (repo or whole org)?"
- repo_health                "How healthy is this repo?"
- release_readiness          "What goes into the next release and is main green?"
- my_work                    "What needs my attention?"
- find_code_owners           "Who owns / should review this file?"
- summarize_activity         "What happened in this repo in the last N days?"
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError, qpath
from gh_insights_mcp.tools import _shapes as S
from gh_insights_mcp.tools._common import (
    Registrar,
    clamp,
    error_excerpt,
    gather_limited,
    gh,
    optional,
    pick,
    truncate,
)
from gh_insights_mcp.tools.actions import job_log_lines, workflow_ref
from gh_insights_mcp.tools.code import commit_checks

FAILED = {"failure", "timed_out", "startup_failure"}
_PR_GQL = """query($o:String!,$n:String!,$num:Int!){repository(owner:$o,name:$n){
  pullRequest(number:$num){reviewDecision mergeStateStatus isDraft
    closingIssuesReferences(first:10){nodes{number title state}}
    reviewThreads(first:100){totalCount nodes{isResolved isOutdated path line
      comments(first:1){nodes{author{login} body}}}}}}}"""


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _iso_date(d: dt.datetime) -> str:
    return d.strftime("%Y-%m-%d")


def _owner_name(ctx: Context, repo: str) -> tuple[str, str, str]:
    base = gh(ctx).repo(repo)
    owner, name = base.removeprefix("/repos/").split("/")
    return base, owner, name


async def _job_failure(ctx: Context, repo: str, job: dict, max_chars: int = 4000) -> dict:
    """Failed steps, annotations and error lines of one failed Actions job."""
    c = gh(ctx)
    base = c.repo(repo)
    lines, annotations = await gather_limited([
        optional(job_log_lines(ctx, repo, job["id"]), []),
        optional(c.get_json(f"{base}/check-runs/{job['id']}/annotations"), []),
    ])
    out = S.job(job)
    if isinstance(annotations, list):
        ann = [{"level": a.get("annotation_level"), "path": a.get("path"),
                "line": a.get("start_line"), "message": truncate(a.get("message") or "", 500)}
               for a in annotations if a.get("annotation_level") in ("failure", "warning")]
        if ann:
            out["annotations"] = ann[:10]
    if isinstance(lines, list) and lines:
        out["error_lines"] = error_excerpt(lines, context=3, max_blocks=5, max_chars=max_chars)
    else:
        out["log"] = "unavailable (logs expired or no permission)"
    return out


def _bump(prs: list[dict]) -> str:
    kinds = {p["kind"] for p in prs}
    if "breaking" in kinds:
        return "major"
    if "feature" in kinds:
        return "minor"
    return "patch" if prs else "none"


def _kind(title: str, labels: list[str]) -> str:
    lab = " ".join(labels).lower()
    t = title.lower()
    if "breaking" in lab or re.match(r"^\w+(\(.+\))?!:", t):
        return "breaking"
    if re.match(r"^feat(\(.+\))?:", t) or any(x in lab for x in ("feature", "enhancement")):
        return "feature"
    if re.match(r"^fix(\(.+\))?:", t) or "bug" in lab:
        return "fix"
    if re.match(r"^(docs|chore|ci|build|test|refactor|style|perf)(\(.+\))?:", t) or any(
            x in lab for x in ("documentation", "dependencies", "chore")):
        return "maintenance"
    return "other"


def _codeowners_regex(pattern: str) -> re.Pattern[str]:
    anchored = pattern.startswith("/") or "/" in pattern.rstrip("/")
    pat = pattern.strip("/")
    rx = ""
    i = 0
    while i < len(pat):
        if pat.startswith("**/", i):
            rx += "(?:.*/)?"
            i += 3
        elif pat.startswith("/**", i) and i + 3 == len(pat):
            rx += "/.*"
            i += 3
        elif pat.startswith("**", i):
            rx += ".*"
            i += 2
        elif pat[i] == "*":
            rx += "[^/]*"
            i += 1
        elif pat[i] == "?":
            rx += "[^/]"
            i += 1
        else:
            rx += re.escape(pat[i])
            i += 1
    prefix = "^" if anchored else "^(?:.*/)?"
    return re.compile(prefix + rx + "(?:/.*)?$")


def codeowners_for(text: str, path: str) -> dict | None:
    """Last matching CODEOWNERS rule wins (GitHub semantics)."""
    match = None
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if _codeowners_regex(parts[0]).match(path.strip("/")):
            match = {"rule": parts[0], "owners": parts[1:], "line": n}
    return match


def register(t: Registrar) -> None:
    @t.read
    async def analyze_pr(ctx: Context, repo: str, number: int) -> dict:
        """Everything about a PR in one call: summary, size and changed areas, CI state with the
        failing checks' error lines and annotations, review decision per reviewer, unresolved
        review threads, mergeability/conflicts, linked issues, plus an `attention` list of what
        blocks merging. Start here for 'review this PR', 'is it ready?', 'why is CI red?'."""
        c = gh(ctx)
        base, owner, name = _owner_name(ctx, repo)
        p = await c.get_json(f"{base}/pulls/{int(number)}")
        head_sha = p["head"]["sha"]
        files, checks, reviews, gql = await gather_limited([
            c.paginate(f"{base}/pulls/{int(number)}/files", limit=300),
            commit_checks(ctx, repo, head_sha),
            c.paginate(f"{base}/pulls/{int(number)}/reviews", limit=100),
            optional(c.graphql(_PR_GQL, {"o": owner, "n": name, "num": int(number)})),
        ])
        files = files[0]
        reviews = reviews[0]
        pr_gql = ((gql.get("repository") or {}).get("pullRequest") or {}) if "unavailable" \
            not in gql else {}

        areas: Counter[str] = Counter()
        for f in files:
            top = f["filename"].split("/", 1)[0] if "/" in f["filename"] else "(root)"
            areas[top] += f.get("additions", 0) + f.get("deletions", 0)
        biggest = sorted(files, key=lambda f: -(f.get("additions", 0) + f.get("deletions", 0)))

        latest: dict[str, str] = {}
        for r in reviews:
            who = S.login(r.get("user")) or "?"
            if r.get("state") != "COMMENTED" or who not in latest:
                latest[who] = r.get("state")

        # error details for failing GitHub Actions checks (check run id == job id)
        failing_runs = [r for r in checks["check_runs"]
                        if r.get("conclusion") in FAILED and r.get("app") == "github-actions"]
        jobs = await gather_limited(
            optional(c.get_json(f"{base}/actions/jobs/{r['id']}")) for r in failing_runs[:3])
        failures = await gather_limited(
            _job_failure(ctx, repo, j, max_chars=3000) for j in jobs if "unavailable" not in j)

        threads = (pr_gql.get("reviewThreads") or {}).get("nodes") or []
        unresolved = [{"path": th.get("path"), "line": th.get("line"),
                       "outdated": th.get("isOutdated"),
                       "first_comment": truncate(
                           ((th.get("comments") or {}).get("nodes") or [{}])[0].get("body") or "",
                           300)}
                      for th in threads if not th.get("isResolved")]

        attention: list[str] = []
        if p.get("state") != "open":
            attention.append(f"PR is {'merged' if p.get('merged') else p.get('state')}")
        if p.get("draft"):
            attention.append("draft")
        if p.get("mergeable") is False or p.get("mergeable_state") == "dirty":
            attention.append("merge conflicts with base")
        if p.get("mergeable_state") == "behind":
            attention.append("branch is behind base (update_pull_branch)")
        if checks["failing"]:
            attention.append(f"{len(checks['failing'])} failing check(s): "
                             f"{', '.join(checks['failing'][:5])}")
        if checks["pending"]:
            attention.append(f"{len(checks['pending'])} check(s) still running")
        changes = [w for w, s in latest.items() if s == "CHANGES_REQUESTED"]
        if changes:
            attention.append(f"changes requested by {', '.join(changes)}")
        if pr_gql.get("reviewDecision") == "REVIEW_REQUIRED":
            attention.append("required review missing")
        if unresolved:
            attention.append(f"{len(unresolved)} unresolved review thread(s)")

        return {
            "pr": {**S.pull(p), "head_sha": head_sha,
                   "body": truncate(p.get("body") or "", 3000)},
            "size": {"files": p.get("changed_files"), "additions": p.get("additions"),
                     "deletions": p.get("deletions"), "commits": p.get("commits")},
            "areas": dict(areas.most_common(10)),
            "biggest_files": [pick(f, "filename", "status", "additions", "deletions")
                              for f in biggest[:15]],
            "ci": {"state": checks["state"], "failing": checks["failing"],
                   "pending": checks["pending"], "total": checks["total"],
                   "failures": failures},
            "reviews": {"decision": pr_gql.get("reviewDecision"), "by_reviewer": latest,
                        "requested": [S.login(r) for r in p.get("requested_reviewers") or []]},
            "unresolved_threads": unresolved[:20],
            "mergeable": p.get("mergeable"), "mergeable_state": p.get("mergeable_state"),
            "merge_state": pr_gql.get("mergeStateStatus"),
            "linked_issues": ((pr_gql.get("closingIssuesReferences") or {}).get("nodes")
                              or []),
            "attention": attention or ["nothing blocking: ready to merge"],
        }

    @t.read
    async def analyze_workflow_failure(ctx: Context, repo: str, run_id: int = 0,
                                       workflow: str = "", branch: str = "") -> dict:
        """'Why did this GitHub Actions run fail?' in one call: failed jobs and steps, error lines
        from the logs, annotations, and what changed (commits, files) since the last successful
        run of the same workflow on the same branch. Without `run_id`, analyses the latest
        failed run (optionally of `workflow` / on `branch`)."""
        c = gh(ctx)
        base = c.repo(repo)
        if not run_id:
            path = (f"{base}/actions/workflows/{workflow_ref(workflow)}/runs" if workflow
                    else f"{base}/actions/runs")
            runs, _ = await c.paginate(path, limit=1, item_key="workflow_runs",
                                       status="failure", branch=branch or None)
            if not runs:
                raise GitHubError("No failed runs found"
                                  + (f" for {workflow}" if workflow else "")
                                  + (f" on {branch}" if branch else "") + ".")
            run_id = runs[0]["id"]
        r = await c.get_json(f"{base}/actions/runs/{int(run_id)}")
        jobs, _ = await c.paginate(f"{base}/actions/runs/{int(run_id)}/jobs", limit=100,
                                   item_key="jobs", filter="latest")
        failed = [j for j in jobs if j.get("conclusion") in FAILED]
        details, prev = await gather_limited([
            gather_limited(_job_failure(ctx, repo, j) for j in failed[:3]),
            optional(c.paginate(f"{base}/actions/workflows/{r['workflow_id']}/runs", limit=5,
                                item_key="workflow_runs", status="success",
                                branch=r.get("head_branch") or None,
                                created=f"<{r['created_at']}"), ([], False)),
        ])
        out: dict = {"run": {**S.run(r), "workflow": r.get("name"),
                             "pull_requests": [x.get("number") for x in
                                               r.get("pull_requests") or []]},
                     "jobs_total": len(jobs),
                     "jobs_failed": [j["name"] for j in failed],
                     "jobs_cancelled": [j["name"] for j in jobs
                                        if j.get("conclusion") == "cancelled"],
                     "failures": details}
        if r.get("conclusion") == "success":
            out["note"] = "This run succeeded."
        elif not failed:
            out["note"] = ("No job failed: the run may have been cancelled, or failed before "
                           "jobs started (workflow file error). Check the run page.")
        good_runs = prev[0] if isinstance(prev, tuple) else []
        if good_runs:
            good = good_runs[0]
            out["last_success"] = S.run(good)
            if good.get("head_sha") and good["head_sha"] != r.get("head_sha"):
                cmp = await optional(c.get_json(
                    f"{base}/compare/{good['head_sha']}...{r['head_sha']}"))
                if "unavailable" not in cmp:
                    out["changes_since_success"] = {
                        "commits": [S.commit(x) for x in (cmp.get("commits") or [])[-20:]],
                        "total_commits": cmp.get("total_commits"),
                        "files": [f["filename"] for f in (cmp.get("files") or [])[:40]],
                    }
            elif good.get("head_sha") == r.get("head_sha"):
                out["changes_since_success"] = "same commit passed before: likely flaky or " \
                                               "environment-related"
        else:
            out["last_success"] = None
        return out

    @t.read
    async def list_failing_workflows(ctx: Context, repo: str = "", org: str = "",
                                     max_repos: int = 20) -> dict:
        """'What's red?': for each workflow, the latest run on the default branch, keeping the
        failing ones. Pass `repo`, or `org` to scan its `max_repos` most recently pushed
        (non-archived) repositories."""
        c = gh(ctx)
        if repo:
            targets = [repo]
        elif org:
            items, _ = await c.paginate(f"/orgs/{c.owner(org)}/repos", limit=clamp(max_repos, 1,
                                                                                    100),
                                        sort="pushed", type="all")
            targets = [r["full_name"] for r in items
                       if not r.get("archived") and c.settings.repo_allowed(r["full_name"])]
        else:
            raise GitHubError("Pass repo or org.")

        async def scan(full: str) -> dict:
            base = c.repo(full)
            info = await c.get_json(base)
            runs, _ = await c.paginate(f"{base}/actions/runs", limit=100,
                                       item_key="workflow_runs",
                                       branch=info["default_branch"], status="completed")
            latest: dict[int, dict] = {}
            for run in runs:
                if run.get("event") == "pull_request":
                    continue
                latest.setdefault(run["workflow_id"], run)
            failing = [{"workflow": x.get("name"), **S.run(x)} for x in latest.values()
                       if x.get("conclusion") in FAILED]
            return {"repo": full, "branch": info["default_branch"],
                    "workflows_checked": len(latest), "failing": failing}

        results = await gather_limited(optional(scan(x)) for x in targets)
        failing = [r for r in results if r.get("failing")]
        errors = [{"repo": x, **r} for x, r in zip(targets, results, strict=True)
                  if "unavailable" in r]
        return {"repos_checked": len(targets), "repos_failing": len(failing),
                "failing": failing, "errors": errors[:10]}

    @t.read
    async def repo_health(ctx: Context, repo: str, stale_days: int = 30) -> dict:
        """Health report for a repository in one call: activity, open/stale PRs and issues,
        CI pass rate on the default branch, latest release, community files, open security
        alerts, plus `flags` for anything that needs attention."""
        c = gh(ctx)
        base = c.repo(repo)
        full = base.removeprefix("/repos/")
        info = await c.get_json(base)
        stale = _iso_date(_now() - dt.timedelta(days=stale_days))

        def count(query: str):
            return optional(c.get_json("/search/issues", q=f"repo:{full} {query}", per_page=5,
                                       sort="updated", order="asc"))

        (open_prs, stale_prs, open_issues, unlabeled, runs, release, community, dependabot,
         code_scan, secrets) = await gather_limited([
            count("is:pr is:open"), count(f"is:pr is:open updated:<{stale}"),
            count("is:issue is:open"), count("is:issue is:open no:label"),
            optional(c.paginate(f"{base}/actions/runs", limit=50, item_key="workflow_runs",
                                branch=info["default_branch"], status="completed"),
                     ([], False)),
            optional(c.get_json(f"{base}/releases/latest")),
            optional(c.get_json(f"{base}/community/profile")),
            optional(c.paginate(f"{base}/dependabot/alerts", limit=100, state="open")),
            optional(c.paginate(f"{base}/code-scanning/alerts", limit=100, state="open")),
            optional(c.paginate(f"{base}/secret-scanning/alerts", limit=100, state="open",
                                hide_secret="true")),
        ])

        def total(x: dict) -> int | str:
            return x.get("total_count", "?") if "unavailable" not in x else "unavailable"

        def alerts(x) -> int | str:
            if isinstance(x, tuple):
                return f"{len(x[0])}+" if x[1] else len(x[0])
            return "unavailable (feature off or no permission)"

        run_list = runs[0] if isinstance(runs, tuple) else []
        concl = Counter(r.get("conclusion") for r in run_list)
        done = sum(concl.values()) - concl.get("skipped", 0) - concl.get("cancelled", 0)
        pass_rate = round(100 * concl.get("success", 0) / done) if done else None
        dep_sev = Counter(((a.get("security_vulnerability") or {}).get("severity"))
                          for a in dependabot[0]) if isinstance(dependabot, tuple) else {}

        out = {
            "repo": S.repo(info),
            "activity": {"pushed_at": info.get("pushed_at"), "open_prs": total(open_prs),
                         f"prs_stale_{stale_days}d": total(stale_prs),
                         "stalest_prs": [S.issue(i) for i in (stale_prs.get("items") or [])[:5]],
                         "open_issues": total(open_issues),
                         "unlabeled_issues": total(unlabeled)},
            "ci": {"runs_sampled": len(run_list), "pass_rate_pct": pass_rate,
                   "conclusions": dict(concl),
                   "last_run": S.run(run_list[0]) if run_list else None},
            "latest_release": (pick(release, "tag_name", "published_at", "html_url")
                               if "unavailable" not in release else None),
            "community": ({"health_pct": community.get("health_percentage"),
                           "missing": [k for k, v in (community.get("files") or {}).items()
                                       if v is None]}
                          if "unavailable" not in community else community),
            "security": {"dependabot_open": alerts(dependabot),
                         "dependabot_by_severity": dict(dep_sev),
                         "code_scanning_open": alerts(code_scan),
                         "secret_scanning_open": alerts(secrets)},
        }
        flags = []
        if info.get("archived"):
            flags.append("repository is archived")
        if pass_rate is not None and pass_rate < 80:
            flags.append(f"CI pass rate on {info['default_branch']} is {pass_rate}%")
        if run_list and run_list[0].get("conclusion") in FAILED:
            flags.append(f"latest default-branch run failed ({run_list[0].get('name')})")
        if isinstance(stale_prs.get("total_count"), int) and stale_prs["total_count"]:
            flags.append(f"{stale_prs['total_count']} PR(s) untouched for {stale_days}+ days")
        if dep_sev.get("critical") or dep_sev.get("high"):
            flags.append(f"{dep_sev.get('critical', 0)} critical / {dep_sev.get('high', 0)} high "
                         "Dependabot alerts")
        if isinstance(secrets, tuple) and secrets[0]:
            flags.append(f"{len(secrets[0])} open secret scanning alert(s)")
        out["flags"] = flags or ["no issues found"]
        return out

    @t.read
    async def release_readiness(ctx: Context, repo: str, base: str = "", head: str = "",
                                include_notes: bool = True) -> dict:
        """'Are we ready to release, and what's in it?': commits and merged PRs since `base`
        (default: latest release tag) on `head` (default branch), grouped as breaking / feature
        / fix / maintenance / other with a suggested semver bump, CI status of `head`, open PRs
        still targeting it, and a draft of GitHub's generated release notes."""
        c = gh(ctx)
        base_path = c.repo(repo)
        full = base_path.removeprefix("/repos/")
        info = await c.get_json(base_path)
        head = head or info["default_branch"]
        since: str | None = None
        if not base:
            rel = await optional(c.get_json(f"{base_path}/releases/latest"))
            if "unavailable" in rel:
                raise GitHubError("No published release found; pass `base` (a tag or sha).")
            base, since = rel["tag_name"], rel.get("published_at") or rel.get("created_at")
        cmp, checks, open_prs = await gather_limited([
            c.get_json(f"{base_path}/compare/{qpath(base)}...{qpath(head)}"),
            commit_checks(ctx, repo, head),
            c.paginate(f"{base_path}/pulls", limit=50, state="open", base=head),
        ])
        if not since:
            first = (cmp.get("merge_base_commit") or {}).get("commit") or {}
            since = (first.get("committer") or {}).get("date")
        merged: list[dict] = []
        if since:
            data = await c.get_json("/search/issues", per_page=100,
                                    q=f"repo:{full} is:pr is:merged base:{head} merged:>{since}")
            for i in data.get("items", []):
                lb = [x["name"] for x in i.get("labels") or []]
                merged.append({"number": i["number"], "title": i["title"],
                               "author": S.login(i.get("user")), "labels": lb,
                               "kind": _kind(i["title"], lb)})
        groups: dict[str, list] = {}
        for pr in merged:
            groups.setdefault(pr["kind"], []).append(
                {k: v for k, v in pr.items() if k != "kind"})
        out: dict = {
            "base": base, "head": head, "since": since,
            "ahead_by": cmp.get("ahead_by"), "commits": cmp.get("total_commits"),
            "files_changed": len(cmp.get("files") or []),
            "merged_prs": len(merged), "by_kind": groups, "suggested_bump": _bump(merged),
            "ci_on_head": {"state": checks["state"], "failing": checks["failing"],
                           "pending": checks["pending"]},
            "open_prs_targeting_head": [S.pull(p) for p in open_prs[0][:20]],
        }
        if include_notes:
            m = re.match(r"^(v?)(\d+)\.(\d+)\.(\d+)", base)
            next_tag = "next"
            if m:
                maj, mi, pa = int(m[2]), int(m[3]), int(m[4])
                bump = out["suggested_bump"]
                maj, mi, pa = ((maj + 1, 0, 0) if bump == "major" else (maj, mi + 1, 0)
                               if bump == "minor" else (maj, mi, pa + 1))
                next_tag = f"{m[1]}{maj}.{mi}.{pa}"
            out["suggested_tag"] = next_tag
            notes = await optional(c.post(f"{base_path}/releases/generate-notes",
                                          {"tag_name": next_tag, "previous_tag_name": base,
                                           "target_commitish": head}))
            out["draft_notes"] = truncate(notes.get("body") or "", 6000) \
                if "unavailable" not in notes else notes
        blockers = []
        if checks["state"] == "failure":
            blockers.append(f"CI failing on {head}: {', '.join(checks['failing'][:5])}")
        if checks["state"] == "pending":
            blockers.append(f"CI still running on {head}")
        if not cmp.get("ahead_by"):
            blockers.append(f"nothing new on {head} since {base}")
        out["blockers"] = blockers or ["none"]
        return out

    @t.read
    async def my_work(ctx: Context, org: str = "", limit: int = 15) -> dict:
        """'What needs my attention?': PRs waiting for my review, my open PRs with CI and review
        state, issues assigned to me, and unread notifications that involve me. Optionally
        limited to one `org`."""
        c = gh(ctx)
        me = await c.viewer()
        scope = f" org:{c.owner(org)}" if org else ""
        n = clamp(limit, 1, 50)
        pr_fields = ("number title url isDraft updatedAt repository{nameWithOwner} "
                     "author{login}")
        query = f"""query($rq:String!,$mq:String!,$aq:String!,$n:Int!){{
          review: search(query:$rq,type:ISSUE,first:$n){{issueCount nodes{{
            ... on PullRequest{{{pr_fields}}}}}}}
          mine: search(query:$mq,type:ISSUE,first:$n){{issueCount nodes{{
            ... on PullRequest{{{pr_fields} reviewDecision mergeable
              commits(last:1){{nodes{{commit{{statusCheckRollup{{state}}}}}}}}}}}}}}
          assigned: search(query:$aq,type:ISSUE,first:$n){{issueCount nodes{{
            ... on Issue{{number title url updatedAt repository{{nameWithOwner}}
              labels(first:5){{nodes{{name}}}}}}}}}}}}"""
        data, notes = await gather_limited([
            c.graphql(query, {
                "rq": f"is:pr is:open archived:false review-requested:{me}{scope}",
                "mq": f"is:pr is:open archived:false author:{me}{scope}",
                "aq": f"is:issue is:open archived:false assignee:{me}{scope}", "n": n}),
            optional(c.paginate("/notifications", limit=50, participating="true"), ([], False)),
        ])

        def pr_row(p: dict) -> dict:
            row = {"repo": (p.get("repository") or {}).get("nameWithOwner"),
                   "number": p.get("number"), "title": p.get("title"),
                   "author": (p.get("author") or {}).get("login"), "draft": p.get("isDraft"),
                   "updated_at": p.get("updatedAt"), "html_url": p.get("url")}
            if "reviewDecision" in p:
                commits = (p.get("commits") or {}).get("nodes") or [{}]
                rollup = ((commits[0].get("commit") or {}).get("statusCheckRollup") or {})
                row.update({"ci": rollup.get("state"), "review": p.get("reviewDecision"),
                            "mergeable": p.get("mergeable")})
            return row

        mine = [pr_row(p) for p in data["mine"]["nodes"] if p]
        notes_list = notes[0] if isinstance(notes, tuple) else []
        reasons = Counter(x.get("reason") for x in notes_list)
        return {
            "user": me,
            "review_requests": {"total": data["review"]["issueCount"],
                                "items": [pr_row(p) for p in data["review"]["nodes"] if p]},
            "my_open_prs": {"total": data["mine"]["issueCount"], "items": mine,
                            "failing_ci": [f"{p['repo']}#{p['number']}" for p in mine
                                           if p.get("ci") in ("FAILURE", "ERROR")],
                            "changes_requested": [f"{p['repo']}#{p['number']}" for p in mine
                                                  if p.get("review") == "CHANGES_REQUESTED"],
                            "approved": [f"{p['repo']}#{p['number']}" for p in mine
                                         if p.get("review") == "APPROVED"]},
            "assigned_issues": {
                "total": data["assigned"]["issueCount"],
                "items": [{"repo": (i.get("repository") or {}).get("nameWithOwner"),
                           "number": i.get("number"), "title": i.get("title"),
                           "labels": [x["name"] for x in (i.get("labels") or {}).get("nodes")
                                      or []],
                           "html_url": i.get("url")} for i in data["assigned"]["nodes"] if i]},
            "unread_notifications": {"total": len(notes_list), "by_reason": dict(reasons)},
        }

    @t.read
    async def find_code_owners(ctx: Context, repo: str, path: str, ref: str = "") -> dict:
        """'Who owns this code / who should review it?': the CODEOWNERS rule matching `path`
        (file or directory) and the people who changed it most recently."""
        c = gh(ctx)
        base = c.repo(repo)
        candidates = [".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"]
        files = await gather_limited(
            optional(c.get_text(f"{base}/contents/{p}", accept="application/vnd.github.raw",
                                ref=ref or None), "") for p in candidates)
        out: dict = {"path": path}
        for name, text in zip(candidates, files, strict=True):
            if isinstance(text, str) and text:
                out["codeowners_file"] = name
                out["match"] = codeowners_for(text, path)
                break
        else:
            out["codeowners_file"] = None
        commits, _ = await c.paginate(f"{base}/commits", limit=50, path=path,
                                      sha=ref or None)
        authors = Counter(S.commit(x)["author"] for x in commits)
        out["recent_committers"] = [{"login": a, "commits": n} for a, n in
                                    authors.most_common(5) if a]
        out["last_change"] = S.commit(commits[0]) if commits else None
        return out

    @t.read
    async def summarize_activity(ctx: Context, repo: str, days: int = 7) -> dict:
        """'What happened lately?': merged PRs, opened and closed issues, releases, commits and
        top contributors in the last `days` days. Good for standups and weekly reports."""
        c = gh(ctx)
        base = c.repo(repo)
        full = base.removeprefix("/repos/")
        days = clamp(days, 1, 90)
        since_dt = _now() - dt.timedelta(days=days)
        since = _iso_date(since_dt)

        def search(qs: str):
            return c.get_json("/search/issues", q=f"repo:{full} {qs}", per_page=50,
                              sort="updated")

        merged, opened, closed, releases, commits = await gather_limited([
            search(f"is:pr is:merged merged:>={since}"),
            search(f"is:issue created:>={since}"),
            search(f"is:issue is:closed closed:>={since}"),
            c.paginate(f"{base}/releases", limit=10),
            c.paginate(f"{base}/commits", limit=300,
                       since=since_dt.strftime("%Y-%m-%dT%H:%M:%SZ")),
        ])
        commit_list = commits[0]
        authors = Counter(S.commit(x)["author"] for x in commit_list)
        recent_rel = [S.release(r) for r in releases[0]
                      if (r.get("published_at") or "") >= since]
        return {
            "repo": full, "since": since, "days": days,
            "merged_prs": {"total": merged.get("total_count"),
                           "items": [{"number": i["number"], "title": i["title"],
                                      "author": S.login(i.get("user"))}
                                     for i in merged.get("items", [])[:30]]},
            "issues_opened": {"total": opened.get("total_count"),
                              "items": [{"number": i["number"], "title": i["title"],
                                         "state": i["state"]}
                                        for i in opened.get("items", [])[:20]]},
            "issues_closed": closed.get("total_count"),
            "releases": recent_rel,
            "commits_on_default_branch": len(commit_list) if not commits[1]
            else f"{len(commit_list)}+",
            "top_contributors": [{"login": a, "commits": n}
                                 for a, n in authors.most_common(8) if a],
        }
