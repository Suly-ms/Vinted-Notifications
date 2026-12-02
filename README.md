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
- **Search builder**: create searches in the web UI (keywords, country, brands with autocomplete, price, condition), no Vinted link needed.
- **Seller country allowlist** and **banned words** filters.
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
5. Create a search in **Queries**: keywords, brands, price, condition.

The web UI is published on `127.0.0.1` only. For remote access, read [SECURITY.md](SECURITY.md).

### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://vinted:vinted@localhost:5432/vinted` | PostgreSQL connection string (set by Compose) |
| `WEB_UI_USERNAME` | `admin` | Web UI login |
| `WEB_UI_PASSWORD` | random, printed at startup | Web UI password. **Set it.** |
| `FLASK_SECRET_KEY` | random per start | Keeps web sessions valid across restarts |
| `BIND_HOST` | `127.0.0.1` (`0.0.0.0` in the image) | Address of the web UI server |
| `WEB_UI_PORT` | `8000` | Web UI port inside the container |
| `WEB_UI_HOST_PORT` | `8000` | Host port of the web UI (Compose). Change it if 8000 is taken. |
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
| Dashboard | Status, statistics, recent items, start/stop ntfy |
| Queries | Create, edit and remove searches (keywords, country, brands, price, condition) |
| Items | Browse the items found, filtered by query |
| Allowlist | Restrict notifications to sellers from given countries (ISO 3166 codes, e.g. `FR`) |
| Configuration | ntfy, refresh delay, banned words, proxies, message template |
| Logs | Application logs |

### Searches

Create searches on the **Queries** page, without leaving the interface:

- **Keywords** and **Vinted country** (vinted.fr, .de, .co.uk…).
- **Brands**: type a few letters and pick from the suggestions (fetched from Vinted).
- **Price** range, in the country's currency. The maximum applies to the **total**: price + Vinted's buyer protection fee. Shipping is not included: Vinted only computes it at checkout.
- **Title must contain / must not contain** (optional): comma-separated words checked against the listing title (case and accents ignored). "Must not contain" is a per-search banword list, on top of the global banwords.
- **Condition**: new with tags, new without tags, very good, good, satisfactory.
- **Seller countries** (optional): your Vinted already lists sellers from other countries who ship to you (a vinted.fr search returns sellers from FR, BE, DE, IT, ES, NL…). Tick countries to keep only those sellers.

A search needs keywords or at least one brand. Saving a search (new or edited) runs it immediately: results appear in **Items** within a few seconds. Listings already online when you create or edit a search are not notified, only new ones.

### Notification template

The notification title is the item title. The body is built from the template set in **Configuration → Advanced**. Available placeholders: `{title}`, `{price}`, `{fee}` (buyer protection), `{total}` (price + fee, shipping excluded), `{brand}`, `{size}`, `{url}`, `{image}`.

```text
💶 {price} + {fee} protection = {total} (+ shipping)
🛍️ {brand}
📏 {size}
```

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
