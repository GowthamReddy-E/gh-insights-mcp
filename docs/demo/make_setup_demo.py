"""Generate the animated walkthroughs in docs/demo/ (one SVG per entry in DEMOS).
Pure Python, no dependencies; rerun after changing the scenes.

    python docs/demo/make_setup_demo.py                                   # writes all demos
    python docs/demo/make_setup_demo.py --demo usage-tour --at 20 -o /tmp/f.svg  # static frame
"""

from __future__ import annotations

import argparse
from html import escape
from pathlib import Path

W, H = 900, 520
PAD_X, TOP, LINE_H = 24, 70, 22
CHAR_W = 8.6           # approx. width of one character; only used for the typing speed
FONT_SIZE = 14
TYPE_CPS = 38          # typing speed (chars/second)
OUT_GAP = 0.35         # pause before each output line
CODE_GAP = 0.12        # pause before each line of file content
SCENE_HOLD = 3.2       # time a finished scene stays on screen

COLORS = {"cmd": "#e6edf3", "prompt": "#3fb950", "out": "#8b949e", "ok": "#3fb950",
          "note": "#d2a8ff", "tool": "#79c0ff", "warn": "#e3b341", "dim": "#6e7681",
          "code": "#a5d6ff"}

REPO = "https://github.com/GowthamReddy-E/gh-insights-mcp.git"
VERSION = "0.2.0"  # the release the JSON demo pins; tests/test_demo.py checks it matches

# Each scene: (title, [(kind, text), ...]). kind "cmd" is typed after the shell prompt ("$ ", or
# "PS> " in the Windows demo); "ask" is typed
# after "> "; everything else appears as output ("code" = file content, "cmd2" = Claude's answer).
TOKEN_SCENE = ("2/4  Create a GitHub token (fine-grained, read-only to start)", [
    ("note", "# github.com -> Settings -> Developer settings -> Fine-grained tokens"),
    ("note", "#   -> Generate new token"),
    ("note", "#   Repository access: only the repos you want the assistant to see"),
    ("note", "#   Permissions (Read): Contents, Issues, Pull requests, Actions,"),
    ("note", "#                       Commit statuses, Metadata"),
    ("note", "#   -> Generate token -> copy it (starts with github_pat_)"),
    ("dim", ""),
    ("warn", "# Keep it secret: never commit it. Put it only in your MCP client config."),
    ("warn", "# Need writes later (comment, re-run, merge)? Add Read and write where needed."),
])

ASK_SCENE = ("4/4  Ask Claude about GitHub (new session, any folder)", [
    ("cmd", "claude"),
    ("ask", "What needs my attention on GitHub today?"),
    ("tool", "● github - my_work ()"),
    ("out", "  ⎿  2 review requests, 3 open PRs (1 failing CI), 4 assigned issues"),
    ("cmd2", "Reviews you owe: acme/api#128 (3 days old), acme/web#77."),
    ("cmd2", "Blocked: acme/api#131, CI fails in 'test' (TypeError in config.py:42)."),
    ("cmd2", "Ready to merge: acme/cli#19 (approved, all checks green)."),
    ("dim", ""),
    ("dim", "Tip: /mcp lists the tools; /mcp__github__standup is a ready-made prompt."),
])

CLONE_SCENES = [
    ("1/4  Install (Python 3.11+)", [
        ("cmd", f"git clone {REPO}"),
        ("cmd", "cd gh-insights-mcp"),
        ("cmd", "python3.12 -m venv .venv"),
        ("cmd", ".venv/bin/pip install -e ."),
        ("ok", "Successfully installed gh-insights-mcp-0.2.0"),
    ]),
    TOKEN_SCENE,
    ("3/4  Register with Claude Code", [
        ("cmd", "claude mcp add github --scope user \\"),
        ("cont", "    -e GITHUB_TOKEN=github_pat_your_token \\"),
        ("cont", "    -e GITHUB_READ_ONLY=true \\"),
        ("cont", '    -- "$(pwd)/.venv/bin/gh-insights-mcp"'),
        ("out", "Added stdio MCP server github to user config"),
        ("cmd", "claude mcp list"),
        ("ok", "github: ~/gh-insights-mcp/.venv/bin/gh-insights-mcp - ✔ Connected"),
    ]),
    ASK_SCENE,
]

JSON_SCENES = [
    ("1/4  Install uv once (runs the server without cloning)", [
        ("cmd", "brew install uv"),
        ("dim", "# Linux / Windows: see https://docs.astral.sh/uv/getting-started/installation/"),
        ("cmd", "uvx --version"),
        ("ok", "uvx 0.14.0"),
    ]),
    TOKEN_SCENE,
    ("3/4  Paste this into your client's MCP config file", [
        ("note", "# Claude Desktop (macOS):"),
        ("note", "#   ~/Library/Application Support/Claude/claude_desktop_config.json"),
        ("code", "{"),
        ("code", '  "mcpServers": {'),
        ("code", '    "github": {'),
        ("code", '      "command": "uvx",'),
        ("code", '      "args": ["--from",'),
        ("code", f'               "git+{REPO}@v{VERSION}",'),
        ("code", '               "gh-insights-mcp"],'),
        ("code", '      "env": {'),
        ("code", '        "GITHUB_TOKEN": "github_pat_your_token",'),
        ("code", '        "GITHUB_READ_ONLY": "true",'),
        ("code", '        "GITHUB_TOOLSETS": "dev"'),
        ("code", "      }"),
        ("code", "    }"),
        ("code", "  }"),
        ("code", "}"),
    ]),
    ("4/4  Restart the client and check", [
        ("note", "# Save, then fully quit and reopen the app (Claude Desktop: Cmd+Q)."),
        ("note", "# First start downloads the server (~25 s); later starts are instant."),
        ("note", "# The same JSON works in Cursor (~/.cursor/mcp.json) and Claude Code (.mcp.json):"),
        ("cmd", "claude mcp list"),
        ("ok", f"github: uvx --from git+.../gh-insights-mcp.git@v{VERSION} gh-insights-mcp"
               " - ✔ Connected"),
        ("ask", "Is acme/api PR #128 ready to merge?"),
        ("tool", '● github - analyze_pr (repo: "acme/api", number: 128)'),
        ("cmd2", "Not yet: 1 failing check (test) and 2 unresolved review threads."),
    ]),
]

TOUR_SCENES = [
    ("1/5  Review a pull request", [
        ("ask", "Review acme/api PR #128. Is anything blocking the merge?"),
        ("tool", '● github - analyze_pr (repo: "acme/api", number: 128)'),
        ("out", "  ⎿  +214 -37 in 6 files (src/auth 80%), CI: 1 failing, 2 unresolved threads"),
        ("tool", '● github - get_pull_diff (repo: "acme/api", number: 128, paths: "src/auth/*")'),
        ("cmd2", "Summary: adds refresh-token rotation to the auth service."),
        ("cmd2", "Blockers:"),
        ("cmd2", "  1. src/auth/tokens.py:58 compares tokens with == (timing attack);"),
        ("cmd2", "     use hmac.compare_digest."),
        ("cmd2", "  2. CI 'test' fails: test_refresh_expired expects 401, gets 500."),
        ("cmd2", "  3. Reviewer @dana asked for a migration note (thread still open)."),
        ("cmd2", "Verdict: request changes. Want me to post this as a review?"),
    ]),
    ("2/5  Find out why CI failed, and which commit broke it", [
        ("ask", "Why did the last CI run on main fail?"),
        ("tool", '● github - analyze_workflow_failure (repo: "acme/api", branch: "main")'),
        ("out", "  ⎿  run 9182 'CI' failed: job test, step 'Run pytest'"),
        ("out", "  ⎿  FAILED tests/test_config.py::test_defaults - KeyError: 'TIMEOUT'"),
        ("out", "  ⎿  last green run 9177; 2 commits since, 3 files changed"),
        ("cmd2", "Root cause: commit 4f2a9c1 'refactor settings' renamed TIMEOUT to"),
        ("cmd2", "REQUEST_TIMEOUT in config.py but not in tests/test_config.py."),
        ("cmd2", "Fix: update the test (or keep TIMEOUT as an alias). Confidence: high."),
    ]),
    ("3/5  Triage and plan (needs write access)", [
        ("ask", "Triage the new issues in acme/web and put the bugs on project 3."),
        ("tool", '● github - list_issues (repo: "acme/web", sort: "created", limit: 10)'),
        ("tool", '● github - search_issues (query: "repo:acme/web is:issue login redirect")'),
        ("cmd2", "#311 bug P1 (dup of #287), #312 feature P3, #313 bug P2, #314 question."),
        ("cmd2", "Apply labels and add #311 and #313 to project 3 as 'Todo'? (y/n)"),
        ("ask", "y"),
        ("tool", '● github - add_labels (repo: "acme/web", number: 311, labels: ["bug"])'),
        ("tool", '● github - add_project_item (owner: "acme", number: 3, issue_number: 311)'),
        ("tool", '● github - update_project_item_field (field: "Status", value: "Todo")'),
        ("ok", "Done: 4 issues labeled, 2 added to the board, #311 marked as duplicate."),
    ]),
    ("4/5  Release", [
        ("ask", "Are we ready to release acme/cli? Draft the notes."),
        ("tool", '● github - release_readiness (repo: "acme/cli")'),
        ("out", "  ⎿  since v1.4.2: 23 commits, 9 merged PRs (3 features, 5 fixes, 1 chore)"),
        ("out", "  ⎿  CI on main: success. Suggested bump: minor -> v1.5.0"),
        ("cmd2", "Ready. Nothing blocks the release."),
        ("cmd2", "## v1.5.0"),
        ("cmd2", "Features: `cli init --template` (#201), JSON output (#205), ..."),
        ("cmd2", "Fixes: Windows path handling (#199), crash on empty config (#204), ..."),
        ("cmd2", "Create it as a draft release?"),
    ]),
    ("5/5  Your MCP client asks before destructive actions", [
        ("ask", "Merge acme/cli#19 and delete the branch."),
        ("tool", '● github - merge_pull (repo: "acme/cli", number: 19, delete_branch: true)'),
        ("warn", "  Claude wants to use merge_pull (destructive). Allow?  [y / n]"),
        ("ask", "y"),
        ("ok", "  ⎿  merged (squash) as 8c1d2e7, branch feat/json-output deleted"),
        ("dim", ""),
        ("note", "# GITHUB_READ_ONLY=true hides every tool that changes GitHub."),
        ("note", "# Every change is recorded in ~/.gh-insights-mcp/audit.jsonl"),
    ]),
]

LINUX_SCENES = [
    ("1/4  Install (Python 3.11+, git)", [
        ("note", "# Ubuntu/Debian: sudo apt install git python3 python3-venv"),
        ("note", "# Fedora: sudo dnf install git python3   (Ubuntu 22.04 has 3.10: use uv)"),
        ("cmd", f"git clone {REPO}"),
        ("cmd", "cd gh-insights-mcp"),
        ("cmd", "python3 -m venv .venv"),
        ("cmd", ".venv/bin/pip install -e ."),
        ("ok", "Successfully installed gh-insights-mcp-0.2.0"),
    ]),
    TOKEN_SCENE,
    ("3/4  Register with Claude Code", [
        ("cmd", "claude mcp add github --scope user \\"),
        ("cont", "    -e GITHUB_TOKEN=github_pat_your_token \\"),
        ("cont", "    -e GITHUB_READ_ONLY=true \\"),
        ("cont", '    -- "$(pwd)/.venv/bin/gh-insights-mcp"'),
        ("out", "Added stdio MCP server github to user config"),
        ("cmd", "claude mcp list"),
        ("ok", "github: ~/gh-insights-mcp/.venv/bin/gh-insights-mcp - ✔ Connected"),
        ("dim", ""),
        ("note", "# Cursor: ~/.cursor/mcp.json   VS Code: .vscode/mcp.json (see the README)"),
    ]),
    ASK_SCENE,
]

WINDOWS_SCENES = [
    ("1/4  Install (PowerShell; Python 3.11+, git)", [
        ("note", "# winget install Python.Python.3.12 Git.Git   (or python.org / git-scm.com)"),
        ("cmd", f"git clone {REPO}"),
        ("cmd", "cd gh-insights-mcp"),
        ("cmd", "py -3.12 -m venv .venv"),
        ("cmd", r".venv\Scripts\pip install -e ."),
        ("ok", "Successfully installed gh-insights-mcp-0.2.0"),
    ]),
    TOKEN_SCENE,
    ("3/4  Register with Claude Code (PowerShell: ` continues a line)", [
        ("cmd", "claude mcp add github --scope user `"),
        ("cont", "    -e GITHUB_TOKEN=github_pat_your_token `"),
        ("cont", "    -e GITHUB_READ_ONLY=true `"),
        ("cont", r'    -- "$PWD\.venv\Scripts\gh-insights-mcp.exe"'),
        ("out", "Added stdio MCP server github to user config"),
        ("cmd", "claude mcp list"),
        ("ok", r"github: C:\Users\you\gh-insights-mcp\...\gh-insights-mcp.exe - ✔ Connected"),
        ("dim", ""),
        ("note", r"# Claude Desktop: %APPDATA%\Claude\claude_desktop_config.json (see README)"),
    ]),
    ASK_SCENE,
]

# file stem -> (window title, scenes[, window style: "mac" (default), "linux" or "windows"])
DEMOS = {
    "setup-clone-cli": ("GitHub MCP: clone + claude mcp add", CLONE_SCENES),
    "setup-linux": ("you@ubuntu: ~ (GitHub MCP on Linux)", LINUX_SCENES, "linux"),
    "setup-windows": ("Windows PowerShell (GitHub MCP on Windows)", WINDOWS_SCENES, "windows"),
    "setup-json-config": ("GitHub MCP: JSON config, no clone (uvx)", JSON_SCENES),
    "usage-tour": ("GitHub MCP: what you can ask", TOUR_SCENES),
}


TYPED = ("cmd", "ask", "cont")


def timeline(scenes: list) -> tuple[list[dict], float]:
    """Compute start/end times of every line and scene."""
    items, t = [], 0.6
    for si, (title, lines) in enumerate(scenes):
        scene_start, y = t, TOP
        scene_items = [{"kind": "title", "text": title, "scene": si, "y": H - 22,
                        "start": scene_start, "type_end": scene_start}]
        for kind, text in lines:
            typed = kind in TYPED
            start = t + (0.25 if typed else CODE_GAP if kind == "code" else OUT_GAP)
            dur = len(text) / TYPE_CPS if typed else 0
            scene_items.append({"kind": kind, "text": text, "scene": si, "y": y,
                                "start": start, "type_end": start + dur})
            t = start + dur + (0.15 if kind == "cont" else 0.3 if typed else 0.1)
            y += LINE_H
        t += SCENE_HOLD
        for it in scene_items:
            it["end"] = t
        items += scene_items
        t += 0.4  # blank screen between scenes
    return items, t


def style_of(demo: str) -> str:
    entry = DEMOS[demo]
    return entry[2] if len(entry) > 2 else "mac"


def shell_prompt(demo: str) -> str:
    return "PS> " if style_of(demo) == "windows" else "$ "


def chrome(style: str, title: str) -> str:
    """Title bar for macOS, Linux (GNOME) or Windows (Windows Terminal) look."""
    t = escape(title)
    if style == "windows":
        return (f'<rect width="{W}" height="{H}" rx="6" fill="#0c0c0c"/>'
                f'<rect width="{W}" height="36" rx="6" fill="#1f1f1f"/>'
                f'<rect y="26" width="{W}" height="10" fill="#1f1f1f"/>'
                f'<rect x="10" y="7" width="160" height="29" rx="4" fill="#0c0c0c"/>'
                f'<text x="22" y="26" class="t" fill="#cccccc" style="font-size:12px">'
                f'❯_  {escape(title.split(" (")[0])}</text>'
                f'<text x="{W - 128}" y="24" class="t" fill="#cccccc" style="font-size:14px">'
                f'─      □      ✕</text>')
    if style == "linux":
        return (f'<rect width="{W}" height="{H}" rx="10" fill="#1d1f21"/>'
                f'<rect width="{W}" height="36" rx="10" fill="#303030"/>'
                f'<rect y="26" width="{W}" height="10" fill="#303030"/>'
                f'<text x="{W / 2}" y="23" text-anchor="middle" class="t" fill="#d0d0d0" '
                f'style="font-size:13px;font-weight:600">{t}</text>'
                + "".join(f'<circle cx="{x}" cy="18" r="9" fill="#454545"/>'
                          for x in (W - 76, W - 50))
                + f'<circle cx="{W - 24}" cy="18" r="9" fill="#e95420"/>'
                f'<text x="{W - 24}" y="22" text-anchor="middle" class="t" fill="#ffffff" '
                f'style="font-size:11px">✕</text>')
    return (f'<rect width="{W}" height="{H}" rx="10" fill="#0d1117"/>'
            f'<rect width="{W}" height="36" rx="10" fill="#161b22"/>'
            f'<rect y="26" width="{W}" height="10" fill="#161b22"/>'
            '<circle cx="22" cy="18" r="6" fill="#ff5f57"/>'
            '<circle cx="42" cy="18" r="6" fill="#febc2e"/>'
            '<circle cx="62" cy="18" r="6" fill="#28c840"/>'
            f'<text x="{W / 2}" y="23" text-anchor="middle" class="t" fill="#8b949e" '
            f'style="font-size:13px">{t}</text>')


def line_svg(it: dict, idx: int, prompt: str = "$ ") -> tuple[str, str]:
    """Return (defs, body) for one line."""
    kind, text, y = it["kind"], it["text"], it["y"]
    if kind == "title":
        body = (f'<text x="{W / 2}" y="{y}" text-anchor="middle" class="t title">'
                f'{escape(text)}</text>')
        return "", body
    prefix = {"cmd": prompt, "ask": "> "}.get(kind, "")
    color = COLORS.get({"cont": "cmd", "ask": "cmd", "cmd2": "cmd"}.get(kind, kind), COLORS["cmd"])
    parts = []
    if prefix:
        pc = COLORS["prompt"] if kind == "cmd" else COLORS["tool"]
        parts.append(f'<tspan fill="{pc}">{escape(prefix)}</tspan>')
    parts.append(f'<tspan fill="{color}">{escape(text)}</tspan>')
    if kind not in TYPED:  # output appears at once: no clip, so no font can ever cut it off
        return "", f'<text x="{PAD_X}" y="{y}" class="t l{idx}">{"".join(parts)}</text>'
    # Typed lines are revealed by a growing clip at ~CHAR_W per character, which opens to the full
    # window width when typing ends, so wider fonts are never truncated.
    clip = (f'<clipPath id="c{idx}"><rect class="r{idx}" x="{PAD_X - 2}" y="{y - 16}" height="22" '
            f'width="{W}"/></clipPath>')
    body = f'<text x="{PAD_X}" y="{y}" class="t l{idx}" clip-path="url(#c{idx})">{"".join(parts)}</text>'
    return clip, body


def build(demo: str, at: float | None = None) -> str:
    window_title, scenes = DEMOS[demo][:2]
    win_style, prompt = style_of(demo), shell_prompt(demo)
    items, total = timeline(scenes)
    defs, bodies, css = [], [], []

    def p(seconds: float) -> str:  # time -> keyframe percentage of the loop
        return f"{100 * seconds / total:.3f}%"

    for i, it in enumerate(items):
        d, b = line_svg(it, i, prompt)
        typed = it["kind"] in TYPED
        prefix_chars = {"cmd": len(prompt), "ask": 2}.get(it["kind"], 0)
        full = (prefix_chars + len(it["text"])) * CHAR_W + 4  # end of typing (approx.)
        if at is not None:  # static frame
            if not (it["start"] <= at < it["end"]):
                continue
            if typed and at < it["type_end"]:
                frac = (at - it["start"]) / max(it["type_end"] - it["start"], 1e-6)
                d = d.replace(f'width="{W}"', f'width="{prefix_chars * CHAR_W + frac * (full - prefix_chars * CHAR_W):.1f}"')
            defs.append(d)
            bodies.append(b)
            continue
        defs.append(d)
        bodies.append(b)
        css.append(f"@keyframes v{i}{{0%,{p(it['start'] - 0.001)}{{opacity:0}}{p(it['start'])},"
                   f"{p(it['end'] - 0.001)}{{opacity:1}}{p(it['end'])},100%{{opacity:0}}}}"
                   f".l{i}{{opacity:0;animation:v{i} {total:.2f}s linear infinite}}")
        if typed:
            w0 = prefix_chars * CHAR_W
            css.append(f"@keyframes w{i}{{0%,{p(it['start'])}{{width:{w0:.1f}px}}"
                       f"{p(it['type_end'] - 0.001)}{{width:{full:.1f}px}}"
                       f"{p(it['type_end'])},100%{{width:{W}px}}}}"
                       f".r{i}{{animation:w{i} {total:.2f}s linear infinite}}")
    style = (
        ".t{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace;"
        f"font-size:{FONT_SIZE}px;white-space:pre}}"
        ".title{fill:#e6edf3;font-weight:600;font-size:15px}" + "".join(css)
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Animated walkthrough: {escape(window_title)}">
<title>{escape(window_title)}: {escape(" / ".join(t for t, _ in scenes))}</title>
<style>{style}</style>
<defs>{"".join(defs)}</defs>
{chrome(win_style, window_title)}
<rect x="0" y="{H - 44}" width="{W}" height="44" fill="#161b22"/><rect x="0" y="{H - 44}" width="{W}" height="1" fill="#30363d"/>
{chr(10).join(bodies)}
</svg>
"""


def out_path(demo: str) -> Path:
    return Path(__file__).with_name(f"{demo}.svg")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", choices=list(DEMOS), help="only this demo (default: all)")
    ap.add_argument("--at", type=float, help="write a static frame at this time (seconds)")
    ap.add_argument("-o", "--out", help="output file (with --demo)")
    a = ap.parse_args()
    for demo in [a.demo] if a.demo else DEMOS:
        out = Path(a.out) if a.out and a.demo else out_path(demo)
        out.write_text(build(demo, a.at), encoding="utf-8")
        total = timeline(DEMOS[demo][1])[1]
        print(f"wrote {out} ({out.stat().st_size} bytes, loop {total:.1f}s)")
