"""Configuration loaded from environment variables (or a .env file)."""

from __future__ import annotations

import fnmatch
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GITHUB_", env_file=".env", extra="ignore")

    # Auth: a personal access token (fine-grained recommended) OR a GitHub App.
    token: SecretStr | None = None
    app_id: str | None = None
    app_private_key: SecretStr | None = None  # PEM contents
    app_private_key_path: Path | None = None  # or a path to the PEM file
    app_installation_id: int | None = None

    # https://api.github.com for github.com; https://HOST/api/v3 for GitHub Enterprise Server.
    api_url: str = "https://api.github.com"
    graphql_url: str | None = None  # derived from api_url when unset

    # TLS: the OS trust store is used by default, so company CAs are trusted.
    verify_ssl: bool = True
    ca_bundle: Path | None = None
    timeout: float = 30.0

    # When true, tools that change GitHub are not registered at all.
    read_only: bool = False
    # Comma-separated tool groups and/or presets, e.g. "dev" or "issues,pulls". Empty = all.
    toolsets: str = ""
    # Lets the model pass "repo" instead of "owner/repo".
    default_owner: str | None = None
    # Optional allow-list of repositories, e.g. "my-org/*,someone/one-repo". Empty = any.
    allowed_repos: str = ""
    # Read cache TTL in seconds (0 disables). Any write clears the cache.
    cache_ttl: float = 30.0
    max_concurrency: int = 8
    # Audit log (JSON lines) of every tool call that changes GitHub. "off" disables the file.
    audit_log: str = "~/.gh-insights-mcp/audit.jsonl"

    @model_validator(mode="after")
    def _check(self) -> Settings:
        has_token = bool(self.token and self.token.get_secret_value())
        has_app = bool(self.app_id)
        if not has_token and not has_app:
            raise ValueError(
                "Set GITHUB_TOKEN (personal access token), or GITHUB_APP_ID + "
                "GITHUB_APP_PRIVATE_KEY(_PATH) + GITHUB_APP_INSTALLATION_ID for GitHub App auth."
            )
        if has_app and not has_token:
            if not (self.app_private_key or self.app_private_key_path):
                raise ValueError("GitHub App auth needs GITHUB_APP_PRIVATE_KEY or "
                                 "GITHUB_APP_PRIVATE_KEY_PATH.")
            if not self.app_installation_id:
                raise ValueError("GitHub App auth needs GITHUB_APP_INSTALLATION_ID.")
            if self.app_private_key_path and not self.app_private_key_path.is_file():
                raise ValueError(f"GITHUB_APP_PRIVATE_KEY_PATH not found: "
                                 f"{self.app_private_key_path}")
        from gh_insights_mcp.tools import PRESETS, TOOLSETS  # local import: avoid cycle

        unknown = set(self.toolset_list) - set(TOOLSETS)
        if unknown:
            raise ValueError(
                f"Unknown GITHUB_TOOLSETS {sorted(unknown)}; groups: {', '.join(TOOLSETS)}; "
                f"presets: {', '.join(PRESETS)}"
            )
        if self.ca_bundle is not None and not self.ca_bundle.is_file():
            raise ValueError(f"GITHUB_CA_BUNDLE file not found: {self.ca_bundle}")
        if not self.api_url.startswith(("https://", "http://")):
            raise ValueError("GITHUB_API_URL must start with https://")
        return self

    @property
    def api_base(self) -> str:
        return self.api_url.rstrip("/")

    @property
    def graphql_endpoint(self) -> str:
        if self.graphql_url:
            return self.graphql_url.rstrip("/")
        base = self.api_base
        if base.endswith("/api/v3"):  # GitHub Enterprise Server
            return base[: -len("/v3")] + "/graphql"
        return base + "/graphql"

    @property
    def web_base(self) -> str:
        base = self.api_base
        if base == "https://api.github.com":
            return "https://github.com"
        return base.removesuffix("/api/v3")

    @property
    def toolset_list(self) -> list[str]:
        """Selected tool groups with presets expanded (empty list = all groups)."""
        from gh_insights_mcp.tools import expand_toolsets  # local import: avoid cycle

        return expand_toolsets([x.strip().lower() for x in self.toolsets.split(",") if x.strip()])

    @property
    def allowed_repo_patterns(self) -> list[str]:
        return [p.strip().lower() for p in self.allowed_repos.split(",") if p.strip()]

    def repo_allowed(self, full_name: str) -> bool:
        pats = self.allowed_repo_patterns
        return not pats or any(fnmatch.fnmatchcase(full_name.lower(), p) for p in pats)

    def private_key_pem(self) -> str:
        if self.app_private_key:
            return self.app_private_key.get_secret_value().replace("\\n", "\n")
        assert self.app_private_key_path is not None
        return self.app_private_key_path.read_text(encoding="utf-8")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
