# Security Policy

## Supported versions

Only the latest release receives fixes.

## Reporting a vulnerability

Do not open a public issue for security problems. Report them privately to the repository owner, for example with GitHub's private vulnerability reporting (Security tab, "Report a vulnerability").

Include the affected version, steps to reproduce, and the impact. You should get an answer within 14 days.

## Security model

The application is self-hosted and multi-account: accounts are created by admins, and each account only sees its own data.

| Control | Implementation |
| --- | --- |
| Authentication | Login required on every API route except `/healthz`, `GET /api/session` and `POST /api/login`; the single-page app shell and its bundled assets are public and contain no data. Passwords hashed with scrypt (werkzeug), at least 10 characters. Signed session cookie; a password change or account deletion ends the account's sessions. Failed logins throttled per username and per client address. The first admin comes from `WEB_UI_USERNAME` / `WEB_UI_PASSWORD` on first start (random password printed to stdout if unset). |
| Authorization | Every query, item, allowlist entry and personal setting belongs to an account; the web UI always filters by the logged-in account. Users, system settings, logs and the ntfy sender are admin-only. No public sign-up. |
| CSRF | Per-session token, required in the `X-CSRF-Token` header on every POST, PUT and DELETE (login included). Session cookie is `HttpOnly`, `SameSite=Strict`. |
| XSS | The Vue front renders user and marketplace data with text interpolation, never `v-html`. The API answers JSON only (`nosniff`). Strict CSP: `script-src 'self'`, no inline scripts, no external scripts, styles or fonts. |
| Secrets | ntfy tokens and eBay secrets are never sent back to the browser. Secrets and passwords are never logged. |
| Outgoing requests (SSRF) | Each account chooses its ntfy server. For non-admin accounts the server must resolve to public addresses only (checked on save and before every send); redirects are not followed and ntfy error bodies are not shown. Admins may use a server on the local network. Residual risk: a DNS change between the check and the request. |
| Input validation | Queries must be `https://www.vinted.<tld>/...` URLs. Settings are validated before they are saved. SQL is always parameterized. |
| Network exposure | Compose publishes ports on `127.0.0.1` only. PostgreSQL is not published. |
| Container | Non-root user (UID 10001), read-only root filesystem, image pinned by digest. |
| Supply chain | Pinned Python dependencies, front dependencies locked in `frontend/package-lock.json` and bundled at build time (nothing loaded from a CDN), base images and GitHub Actions pinned by digest/SHA, `pip-audit`, `npm audit` and Dependabot (pip, npm, Docker, Actions). |

## Deployment hardening

1. **Set strong values** for `WEB_UI_PASSWORD`, `POSTGRES_PASSWORD` and `FLASK_SECRET_KEY` in `.env` (`openssl rand -hex 24`). Never commit `.env`.
2. **Remote access:** over plain HTTP, passwords and session cookies travel in clear text. Put the web UI behind HTTPS (a reverse proxy such as Caddy or Traefik) and set `SESSION_COOKIE_SECURE=true`, or use an SSH tunnel or a VPN (WireGuard, Tailscale). Do not publish port 8000 directly on the Internet. Behind a proxy, every client shares the proxy's address for login throttling.
3. **ntfy topics:** on a public server (ntfy.sh), anyone who knows a topic name can read and post to it.
   - Keep the generated random topic.
   - Better: self-host ntfy, or use an account with an access token and a reserved topic.
4. **Proxy lists:** use only sources you trust. Every Vinted request goes through them.

## Audit

[AUDIT.md](AUDIT.md) lists the findings of the latest audit and how each one was resolved.
