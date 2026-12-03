# Deal Watcher

> Formerly **Vinted-Notifications**. Renamed in 2.1 when eBay was added: it now watches several marketplaces.

A real-time notification system for second-hand listings on **Vinted** (every country domain) and **eBay**. Get a
push notification on your phone, through [ntfy](https://ntfy.sh), when an item matching your search is posted.
Sources are pluggable: more marketplaces can be added later (see [AGENTS.md](AGENTS.md#adding-a-source)).

![Deal Watcher](https://github.com/user-attachments/assets/f2788511-5a8a-4a8d-8198-a4135081a3d8)

> **Version 2.0** replaces the Telegram bot with ntfy and SQLite with PostgreSQL. To upgrade from 1.x, see
> [Upgrading from 1.x](#upgrading-from-1x).

---

## Features

- **Web UI**: a single-page app (Vue 3, light and dark themes, works on mobile) to manage searches, items, filters and settings, behind a login. Several accounts, each with its own data.
- **Several marketplaces**: one search runs on Vinted (every domain), eBay (official Browse API, 14 sites), or both.
  Each listing shows where it comes from.
- **Push notifications with ntfy**: on the public ntfy.sh server or your own. Each notification shows the item photo and opens the listing.
- **Search builder**: create searches in the web UI (keywords, sources, country, brands with autocomplete, price, condition), no marketplace link needed.
- **Seller country allowlist** and **banned words** filters.
- **Proxy support**: HTTP and SOCKS proxies, either a fixed list or a list fetched from a URL.

---

## Quickstart (Docker Compose)

Prerequisites: Docker with the Compose plugin.

```bash
git clone <this repository> deal-watcher
cd deal-watcher
cp .env.example .env
# Edit .env: set POSTGRES_PASSWORD and WEB_UI_PASSWORD (for example with: openssl rand -hex 24)
docker compose up -d --build
```

Then:

1. Open <http://localhost:8000> and log in with `WEB_UI_USERNAME` / `WEB_UI_PASSWORD` from `.env`. On first start they become the **admin account**; afterwards, change the password in **My settings** (the variables are not read again).
2. Go to **My settings → Notifications (ntfy)**.
   - A random topic is pre-filled. Keep it, or set your own server, topic and access token.
   - Click **Send test notification** to check the setup.
3. In the [ntfy app](https://ntfy.sh/docs/subscribe/phone/) (Android, iOS or web), subscribe to the same server and topic.
4. As admin, start the **ntfy sender** in **System** (and tick "Start the ntfy sender automatically").
5. Create a search in **Searches**: keywords, brands, price, condition.
6. Optional: create accounts for other people in **Users**.

### Accounts

Each account has its own searches, items, allowlist, banwords, message template, ntfy topic and **eBay keys**. Accounts never see each other's data. There is no public sign-up: admins create accounts in **Users** (and can reset passwords, grant admin rights or delete an account with all its data). Admins also manage the system settings (refresh delay, proxies, user agents), the ntfy sender and the logs.

Forgot the admin password? `docker compose exec deal-watcher python -m scripts.reset_password admin`.

The web UI is published on `127.0.0.1` only. For remote access, read [SECURITY.md](SECURITY.md).

### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://vinted:vinted@localhost:5432/vinted` | PostgreSQL connection string (set by Compose) |
| `WEB_UI_USERNAME` | `admin` | Username of the first admin account (first start only) |
| `WEB_UI_PASSWORD` | random, printed at startup | Password of the first admin account (first start only). **Set it.** |
| `FLASK_SECRET_KEY` | random per start | Signs login sessions. **Set it**, or everyone is logged out at each restart |
| `SESSION_COOKIE_SECURE` | `false` | Set `true` when the UI is served over HTTPS |
| `BIND_HOST` | `127.0.0.1` (`0.0.0.0` in the image) | Address of the web UI server |
| `WEB_UI_PORT` | `8000` | Web UI port inside the container |
| `WEB_UI_HOST_PORT` | `8000` | Host port of the web UI (Compose). Change it if 8000 is taken. |
| `DB_POOL_MAX_SIZE` | `5` | Connections per process |

---

## Running without Docker

Prerequisites: Python 3.12 or later, Node.js 24 (to build the web UI), and a PostgreSQL 14+ database.

```bash
pip install -r requirements.txt
(cd frontend && npm ci && npm run build)   # web UI, needs Node 24; writes web_ui_plugin/dist
export DATABASE_URL=postgresql://vinted:secret@localhost:5432/vinted
export WEB_UI_PASSWORD=choose-one
python deal_watcher.py
```

The schema is created automatically on first start (`migrations/`).

---

## Usage

### Web UI

| Page | Purpose |
| --- | --- |
| Dashboard | Your statistics, recent items, turn your notifications on or off |
| Searches | Create, edit and remove searches (keywords, country, brands, price, condition) |
| Items | Browse the items found, filtered by query |
| Allowlist | Restrict notifications to sellers from given countries (ISO 3166 codes, e.g. `FR`) |
| My settings | Your ntfy topic, eBay keys, banwords, message template and password |
| Users (admin) | Create, delete and manage accounts |
| System (admin) | Refresh delay, items per query, proxies, user agents, ntfy sender |
| Logs (admin) | Application logs |

### Searches

Create searches on the **Searches** page, without leaving the interface:

- **Search on**: Vinted, eBay, or both. eBay needs API keys first (see [eBay](#ebay)).
- **Keywords**, **Vinted site** (vinted.fr, .de, .co.uk…) and **eBay site** (ebay.fr, .de, .co.uk, .com…).
- **Brands** (Vinted only): type a few letters and pick from the suggestions (fetched from Vinted).
- **Price** range, in the Vinted site's currency (pick an eBay site with the same currency). The maximum applies to the **total**:
  - Vinted: price + buyer protection fee. Shipping is not included: Vinted only computes it at checkout.
  - eBay: price + cheapest shipping to the eBay site's country.
- **Title must contain / must not contain** (optional): comma-separated words checked against the listing title (case and accents ignored). "Must not contain" is a per-search banword list, on top of the global banwords.
- **Condition**: new with tags, new without tags, very good, good, satisfactory.
- **Seller countries** (optional): your Vinted already lists sellers from other countries who ship to you (a vinted.fr search returns sellers from FR, BE, DE, IT, ES, NL…). Tick countries to keep only those sellers.

A Vinted search needs keywords or at least one brand; an eBay search needs keywords. eBay searches only return fixed-price and best-offer listings that ship to the eBay site's country (no auctions). Saving a search (new or edited) runs it immediately: results appear in **Items** within a few seconds. Listings already online when you create or edit a search are not notified, only new ones.

### Notification template

The notification title is the item title. The body is built from the template set in **My settings → Filters and message**. Available placeholders: `{title}`, `{price}`, `{total}` (what the max price applies to), `{costs}` (what is added to the price, e.g. `+ 0.95 EUR protection, shipping extra` or `+ 4.99 EUR shipping`), `{fee}` (Vinted buyer protection), `{shipping}` (eBay), `{source}` (Vinted, eBay), `{brand}`, `{size}`, `{url}`, `{image}`.

```text
💶 {total} ({price} {costs})
🛍️ {brand}
📏 {size}
🏪 {source}
```

### eBay

eBay searches use the official [Browse API](https://developer.ebay.com/api-docs/buy/browse/overview.html), which is free:

1. Create an account on [developer.ebay.com](https://developer.ebay.com) and create an application (keyset).
2. Copy the **Production** Client ID (App ID) and Client Secret (Cert ID) to **My settings → eBay**, save, then click **Test the connection**. Each account uses its own keys and quota.
3. Tick **eBay** on your searches.

The default quota is 5,000 calls a day. Each eBay search runs at most every **Search interval per query** seconds (300 s by default, about 17 eBay searches). The secret is never shown again in the web UI.

### Proxies

An admin configures them in **System → Proxies**:

- Separate several proxies with `;`.
- Supported formats: `host:port`, `http://user:pass@host:port`, `socks5://host:port`.
- You can also give an http(s) link to a list with one proxy per line.

---

## Upgrading from 1.x

Version 2.0 uses PostgreSQL. Import your old SQLite database once:

```bash
docker compose up -d --build
docker compose cp ./data/vinted_notifications.db deal-watcher:/tmp/old.db
docker compose exec deal-watcher python -m scripts.import_sqlite /tmp/old.db
```

The import copies queries, items, the allowlist and general settings. Then configure ntfy in the web UI. The Telegram settings and the old HTML message template are not imported.

## Updating

```bash
git pull
docker compose up -d --build
```

Database migrations run automatically at startup. The web UI footer shows when a new release is out.

### Prebuilt image

Each release publishes a multi-arch image (amd64, arm64) to GitHub Container Registry:
`ghcr.io/suly-ms/deal-watcher:latest` (or a version tag such as `v2.3.0`). To use it instead of building locally,
replace `build: .` and `image: deal-watcher:local` in `docker-compose.yml` with:

```yaml
    image: ghcr.io/suly-ms/deal-watcher:latest
```

Then update with `docker compose pull && docker compose up -d`.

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
