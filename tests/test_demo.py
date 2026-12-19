"""The demo SVGs in docs/demo must stay valid, up to date, complete and free of secrets."""

import importlib.util
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

DEMO_DIR = Path(__file__).resolve().parents[1] / "docs" / "demo"
MAX_LINE_CHARS = 84  # what fits in the 900px window with common monospace fonts


def _generator():
    spec = importlib.util.spec_from_file_location("make_setup_demo",
                                                  DEMO_DIR / "make_setup_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _generator()


@pytest.mark.parametrize("demo", list(GEN.DEMOS))
def test_demo_svg_is_up_to_date_and_valid(demo):
    svg = GEN.out_path(demo)
    assert svg.read_text(encoding="utf-8").replace("\r\n", "\n") == GEN.build(demo), (
        f"{svg.name} is stale: run `python docs/demo/make_setup_demo.py`"
    )
    assert ET.fromstring(GEN.build(demo)).tag.endswith("svg")


@pytest.mark.parametrize("demo,must_show", [
    ("setup-clone-cli", ["1/4", "4/4", "git clone", "claude mcp add github --scope user",
                         "claude mcp list", "GITHUB_READ_ONLY=true"]),
    ("setup-linux", ["1/4", "4/4", "python3 -m venv .venv", "/.venv/bin/gh-insights-mcp",
                     "claude mcp list", "~/.cursor/mcp.json"]),
    ("setup-windows", ["1/4", "4/4", "winget install", "py -3.12 -m venv .venv",
                       r".venv\Scripts\gh-insights-mcp.exe", "PS&gt; ", "%APPDATA%"]),
    ("setup-json-config", ["1/4", "4/4", "brew install uv", '"command": "uvx"',
                           "gh-insights-mcp.git", '"mcpServers"', "claude_desktop_config.json"]),
    ("usage-tour", ["1/5", "5/5", "analyze_pr", "analyze_workflow_failure",
                    "update_project_item_field", "release_readiness", "merge_pull"]),
])
def test_demo_covers_all_steps(demo, must_show):
    text = GEN.build(demo)
    for snippet in must_show:
        assert snippet.replace('"', "&quot;") in text or snippet in text, snippet


@pytest.mark.parametrize("demo", list(GEN.DEMOS))
def test_demo_has_placeholders_only_and_fits(demo):
    text = GEN.build(demo)
    assert not re.search(r"ghp_[A-Za-z0-9]{20}|github_pat_[A-Za-z0-9_]{30}", text)
    for _, lines in GEN.DEMOS[demo][1]:
        for kind, line in lines:
            prefix = {"cmd": len(GEN.shell_prompt(demo)), "ask": 2}.get(kind, 0)
            width = len(line) + prefix
            assert width <= MAX_LINE_CHARS, f"too wide ({width}): {line}"


def test_json_demo_pins_the_current_release():
    from gh_insights_mcp import __version__

    assert GEN.VERSION == __version__
    assert f"gh-insights-mcp.git@v{__version__}" in GEN.build("setup-json-config")


def test_readme_pins_the_current_release():
    from gh_insights_mcp import __version__

    readme = (DEMO_DIR.parents[1] / "README.md").read_text(encoding="utf-8")
    assert f"gh-insights-mcp.git@v{__version__}" in readme


@pytest.mark.parametrize("demo", list(GEN.DEMOS))
def test_static_frames_render(demo):
    for t in (1.0, 12.0, 20.0, 28.0):
        ET.fromstring(GEN.build(demo, at=t))
