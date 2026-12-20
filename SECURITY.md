# Security policy

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private vulnerability reporting
(Security → Report a vulnerability) on this repository.

## Scope

In scope: token leakage (logs, errors, audit log, redirects), bypassing `GITHUB_READ_ONLY` or
`GITHUB_ALLOWED_REPOS`, a write tool registered as read-only, path or URL injection through tool
arguments, reaching other repos through the API passthrough (`github_api_*`, `github_graphql*`)
while `GITHUB_ALLOWED_REPOS` is set, and returning or logging secret values (`set_secret`
encrypts them locally with GitHub's public key).

## Recommendations for users

- Use a fine-grained token limited to the repositories you need, start with
  `GITHUB_READ_ONLY=true`, and set `GITHUB_ALLOWED_REPOS`.
- Content from GitHub (issues, PRs, comments, files, logs) can contain prompt-injection text.
  Keep confirmations on for destructive tools in your MCP client.
