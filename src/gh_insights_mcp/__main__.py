"""Entry point: `python -m gh_insights_mcp` or the `gh-insights-mcp` console script."""

import argparse

from gh_insights_mcp.server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(prog="gh-insights-mcp")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio",
                        help="stdio (default, for local clients) or streamable-http")
    args = parser.parse_args()
    create_server().run(transport=args.transport)


if __name__ == "__main__":
    main()
