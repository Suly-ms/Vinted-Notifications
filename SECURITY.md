# Security Policy

## Supported versions

Only the latest release receives fixes.

## Reporting a vulnerability

Do not open a public issue for security problems. Report them privately to the repository owner, for example with GitHub's private vulnerability reporting (Security tab, "Report a vulnerability").

Include the affected version, steps to reproduce, and the impact. You should get an answer within 14 days.

## Security model

The application is single-user and self-hosted.

| Control | Implementation |
| --- | --- |
| Authentication | HTTP Basic on every web UI route except `/healthz` and static files. Credentials come from `WEB_UI_USERNAME` / `WEB_UI_PASSWORD`; without a password a random one is generated and printed to stdout at startup. |
| CSRF | Per-session token, required on every POST (form field or `X-CSRF-Token` header). Session cookie is `HttpOnly`, `SameSite=Strict`. |
| XSS | Jinja autoescaping. User and Vinted data are inserted with `textContent`, never `innerHTML`. Strict CSP: no external scripts, styles or fonts. |
| Secrets | The ntfy token is never sent back to the browser. Secrets are never logged. |
| Input validation | Queries must be `https://www.vinted.<tld>/...` URLs. Settings are validated before they are saved. SQL is always parameterized. |
| Network exposure | Compose publishes ports on `127.0.0.1` only. PostgreSQL is not published. |
| Container | Non-root user (UID 10001), read-only root filesystem, image pinned by digest. |
| Supply chain | Pinned dependencies, Bootstrap served locally, GitHub Actions pinned by SHA, `pip-audit` and Dependabot. |

## Deployment hardening

1. **Set strong values** for `WEB_UI_PASSWORD` and `POSTGRES_PASSWORD` in `.env` (`openssl rand -hex 24`). Never commit `.env`.
2. **Remote access:** HTTP Basic sends credentials in clear text over plain HTTP. Put the web UI behind HTTPS (a reverse proxy such as Caddy or Traefik), or use an SSH tunnel or a VPN (WireGuard, Tailscale). Do not publish port 8000 directly on the Internet.
3. **ntfy topics:** on a public server (ntfy.sh), anyone who knows a topic name can read and post to it.
   - Keep the generated random topic.
   - Better: self-host ntfy, or use an account with an access token and a reserved topic.
4. **RSS feed (port 8080):** it is unauthenticated and reveals your searches. Expose it only on a trusted network or behind an authenticating reverse proxy.
5. **Proxy lists:** use only sources you trust. Every Vinted request goes through them.

## Audit

[AUDIT.md](AUDIT.md) lists the findings of the latest audit and how each one was resolved.
