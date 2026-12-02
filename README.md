# Vinted-Notifications

A real-time notification system for Vinted listings that works across all Vinted country domains. Get a push
notification on your phone, through [ntfy](https://ntfy.sh), when an item matching your search is posted.

![Vinted-Notifications](https://github.com/user-attachments/assets/f2788511-5a8a-4a8d-8198-a4135081a3d8)

> **Version 2.0** replaces the Telegram bot with ntfy and SQLite with PostgreSQL. To upgrade from 1.x, see
> [Upgrading from 1.x](#upgrading-from-1x).

---

## Features

- **Web UI**: manage queries, filters and settings from your browser, behind a login.
- **Multi-country**: works on every Vinted domain.
- **Push notifications with ntfy**: on the public ntfy.sh server or your own. Each notification shows the item photo and opens the listing.
- **Multiple queries**: paste any Vinted search URL, filters included.
- **Seller country allowlist** and **banned words** filters.
- **RSS feed** for any RSS reader.
- **Proxy support**: HTTP and SOCKS proxies, either a fixed list or a list fetched from a URL.

---

## Quickstart (Docker Compose)

Prerequisites: Docker with the Compose plugin.

```bash
git clone <this repository> vinted-notifications
cd vinted-notifications
cp .env.example .env
# Edit .env: set POSTGRES_PASSWORD and WEB_UI_PASSWORD (for example with: openssl rand -hex 24)
docker compose up -d --build
```

Then:

1. Open <http://localhost:8000> and log in with `WEB_UI_USERNAME` / `WEB_UI_PASSWORD` from `.env`.
2. Go to **Configuration → ntfy Notifications**.
   - A random topic is pre-filled. Keep it, or set your own server, topic and access token.
   - Click **Send test notification** to check the setup.
3. In the [ntfy app](https://ntfy.sh/docs/subscribe/phone/) (Android, iOS or web), subscribe to the same server and topic.
4. Start **ntfy Notifications** from the dashboard, and enable **Auto Start** so it starts with the app.
5. Add a query: paste a Vinted search URL in **Queries**.

The web UI and the RSS feed are published on `127.0.0.1` only. For remote access, read [SECURITY.md](SECURITY.md).

### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://vinted:vinted@localhost:5432/vinted` | PostgreSQL connection string (set by Compose) |
| `WEB_UI_USERNAME` | `admin` | Web UI login |
| `WEB_UI_PASSWORD` | random, printed at startup | Web UI password. **Set it.** |
| `FLASK_SECRET_KEY` | random per start | Keeps web sessions valid across restarts |
| `BIND_HOST` | `127.0.0.1` (`0.0.0.0` in the image) | Address of the web UI and RSS servers |
| `WEB_UI_PORT` | `8000` | Web UI port |
| `DB_POOL_MAX_SIZE` | `5` | Connections per process |

---

## Running without Docker

Prerequisites: Python 3.12 or later, and a PostgreSQL 14+ database.

```bash
pip install -r requirements.txt
export DATABASE_URL=postgresql://vinted:secret@localhost:5432/vinted
export WEB_UI_PASSWORD=choose-one
python vinted_notifications.py
```

The schema is created automatically on first start (`migrations/`).

---

## Usage

### Web UI

| Page | Purpose |
| --- | --- |
| Dashboard | Status, statistics, recent items, start/stop ntfy and RSS |
| Queries | Add, rename, edit and remove Vinted search URLs |
| Items | Browse the items found, filtered by query |
| Allowlist | Restrict notifications to sellers from given countries (ISO 3166 codes, e.g. `FR`) |
| Configuration | ntfy, RSS, refresh delay, banned words, proxies, message template |
| Logs | Application logs |

### Queries

Paste a full Vinted search URL. Filters are kept:

```text
https://www.vinted.fr/catalog?search_text=nike%20shoes&price_to=50&currency=EUR&brand_ids[]=53
```

Brand pages such as `https://www.vinted.fr/brand/53-nike` also work. Only Vinted domains are accepted.

### Notification template

The notification title is the item title. The body is built from the template set in **Configuration → Advanced**. Available placeholders: `{title}`, `{price}`, `{brand}`, `{size}`, `{url}`, `{image}`.

```text
💶 {price}
🛍️ {brand}
📏 {size}
```

### RSS feed

Enable it in the web UI, then subscribe to <http://localhost:8080>. It keeps the last *Maximum Items* notifications in memory.

### Proxies

Configure them in **Configuration → Proxy Settings**:

- Separate several proxies with `;`.
- Supported formats: `host:port`, `http://user:pass@host:port`, `socks5://host:port`.
- You can also give an http(s) link to a list with one proxy per line.

---

## Upgrading from 1.x

Version 2.0 uses PostgreSQL. Import your old SQLite database once:

```bash
docker compose up -d --build
docker compose cp ./data/vinted_notifications.db vinted-notifications:/tmp/old.db
docker compose exec vinted-notifications python -m scripts.import_sqlite /tmp/old.db
```

The import copies queries, items, the allowlist and general settings. Then configure ntfy in the web UI. The Telegram settings and the old HTML message template are not imported.

## Updating

```bash
git pull
docker compose up -d --build
```

Database migrations run automatically at startup.

## Documentation

- [DESIGN.md](DESIGN.md): architecture, processes, data model.
- [SECURITY.md](SECURITY.md): security model, deployment hardening, reporting vulnerabilities.
- [CONTRIBUTING.md](CONTRIBUTING.md): development setup and tests.
- [AUDIT.md](AUDIT.md): security, bug and obsolescence audit, with the status of each finding.

## License

[GNU Affero General Public License v3.0](LICENSE).

## Acknowledgements

- Fork of [Fuyucch1/Vinted-Notifications](https://github.com/Fuyucch1/Vinted-Notifications).
- Thanks to [herissondev](https://github.com/herissondev) for pyVinted, which `pyVintedVN` is derived from.
