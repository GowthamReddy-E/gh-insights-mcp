# Demos

The animated walkthroughs in the README and the usage guide are generated, not recorded:

| File | Shows |
|------|-------|
| `setup-clone-cli.svg` | Option A on macOS: clone, install, create a token, `claude mcp add`, ask a question |
| `setup-linux.svg` | Option A on Linux (GNOME-style window): apt/dnf, `python3 -m venv`, `claude mcp add` |
| `setup-windows.svg` | Option A on Windows (PowerShell window): winget, `py -3.12`, `.venv\Scripts`, backtick line breaks |
| `setup-json-config.svg` | Option B: install uv, create a token, paste the JSON config (`uvx`), restart and check |
| `usage-tour.svg` | What you can ask: review a PR, why CI failed, triage onto a project, release, merge |

```bash
python docs/demo/make_setup_demo.py     # regenerate all demos after editing the scenes
python docs/demo/make_setup_demo.py --demo usage-tour --at 20 -o /tmp/frame.svg  # static frame
```

`tests/test_demo.py` fails if an SVG is out of date with the script, if a line is too wide for the
window, if a demo contains something that looks like a real token, or if the JSON demo's `@vX.Y.Z`
doesn't match the package version (update `VERSION` when releasing). Commit the script and the SVGs
together. Use placeholders only (`acme/api`, `github_pat_your_token`): never real repo names or
tokens.

Want a real screen recording too? Record with QuickTime (File → New Screen Recording; Windows: Win+Alt+R or the Snipping Tool; Linux: GNOME's Ctrl+Shift+Alt+R), then open
`README.md` on github.com → edit → drag the `.mp4` into the editor. GitHub uploads it and inserts a
link that plays inline. Don't commit video files to the repo: GitHub won't play them inline.
