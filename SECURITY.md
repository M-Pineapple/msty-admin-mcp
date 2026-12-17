# Security

Msty Admin MCP is read-only by default. All inventory, health, analytics, and database query tools open the Msty Studio SQLite database read-only and redact credential columns, bearer tokens, JWTs, URL userinfo, and secret header or environment values.

## Write gate and secret handling

- Persona and prompt writes to Msty Studio require explicit opt-in (`MSTY_ALLOW_STUDIO_WRITES=1`), `confirm=true`, a supported Studio version (`2.4` to `2.9.x` or `3.0.x`), a timestamped SQLite + WAL backup, and Msty Studio fully closed.
- Toolbox tools, toolsets, and skills are exported as import packs under `~/.msty-admin/imports/` and are never written directly into Studio's database.
- Local inference backends bind loopback (`127.0.0.1`) by default. Pass `ANTHROPIC_API_KEY` only via environment variables if you use Phase 6 Bloom evaluation tools. Never commit keys or `.env` files.

## Reporting a vulnerability

Use GitHub's private advisory form:

https://github.com/M-Pineapple/msty-admin-mcp/security/advisories/new

Do not open a public issue for a vulnerability.
