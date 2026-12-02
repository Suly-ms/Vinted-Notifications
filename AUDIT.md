# Audit du dépôt Vinted-Notifications

- Date : 2026-12-02
- Version auditée : `1.0.5.4` (commit `4e3ff4f`)
- Périmètre : tout le code Python, les templates de l'interface web, le Dockerfile, docker-compose et la CI GitHub Actions.
- Méthode : lecture statique du code. Aucun test dynamique n'a été lancé, et aucun test automatisé n'existe dans le dépôt.

Échelle de sévérité : **Critique** > **Haute** > **Moyenne** > **Basse**.

---

## 0. Statut des corrections (v2.0.0, branche `refactor/ntfy-postgres-audit`)

Les sections 1 à 3 décrivent l'état de la version 1.0.5.4. Leurs références de lignes renvoient à cette version. La v2.0.0 remplace aussi le bot Telegram par ntfy et SQLite par PostgreSQL.

Vérifications faites :

- `ruff` et `black` passent ;
- 70 tests `pytest`, dont l'intégration PostgreSQL 18, passent ;
- `pip-audit` ne trouve aucune vulnérabilité connue ;
- test de bout en bout avec `docker compose` et un serveur ntfy local : authentification, CSRF, sauvegarde de la config, notification ntfy reçue, arrêt propre.

| # | Statut | Correction |
| --- | --- | --- |
| S1 | Corrigé | Auth HTTP Basic obligatoire (mot de passe aléatoire affiché sur stdout s'il n'est pas défini). Bind `127.0.0.1` par défaut, ports compose sur loopback. Token ntfy jamais renvoyé au navigateur. |
| S2 | Corrigé | Token CSRF par session sur tous les POST (formulaire ou en-tête `X-CSRF-Token`). Cookie `SameSite=Strict`. |
| S3 | Supprimé | Bot Telegram retiré. ntfy est en envoi seul : aucune commande entrante. |
| S4 | Corrigé | Logs et banwords insérés via `textContent`. Alertes JS en texte. CSP stricte. |
| S5 | Supprimé | `get_query_id_by_rowid` retiré. Tout le SQL est paramétré (`%s`). |
| S6 | Corrigé | ntfy reçoit du texte brut en JSON, donc plus d'injection HTML. Le flux RSS est échappé par feedgen (testé). |
| S7 | Corrigé | Lien de liste de proxys limité à http(s), derrière l'auth et le CSRF. URL de requête limitée aux domaines Vinted, ce qui empêche aussi d'envoyer des cookies vers un autre hôte. |
| S8 | Corrigé | waitress pour l'UI et le RSS. |
| S9 | Corrigé | Dépendances épinglées. Bootstrap 5.3.9 servi en local. Images Docker épinglées par digest. Actions épinglées par SHA. `permissions:` ajouté. Build local au lieu de `latest`. Dependabot couvre aussi Docker. |
| F1 | Corrigé | try/except dans toutes les boucles, et superviseur qui relance tout processus mort. |
| F2 | Corrigé | `rss_max_items` converti en entier. Buffer circulaire `deque(maxlen)` (testé). |
| F3 | Supprimé | Code Telegram retiré. `core.query_display_name` gère tous les cas. |
| F4 | Atténué | ntfy réessaie 6 fois avec backoff exponentiel. Une notification n'est perdue qu'après ~1 min d'indisponibilité du serveur, et c'est logué. |
| F5 | Corrigé | Le dispatcher n'alimente que les plugins actifs. Files bornées à 1000. |
| F6 | Corrigé | Fenêtre « nouveau » = max(20 min, 2 cycles). |
| F7 | Corrigé | Item sans photo ignoré proprement (testé). |
| F8 | Corrigé | try/except par requête. |
| F9 | Corrigé | Timeouts sur tous les appels HTTP. |
| F10 | Corrigé | Vérification de version en cache 6 h, timeout de 5 s. |
| F11 | Corrigé | Proxy sans schéma traité en `http://` pour les deux clés. Support SOCKS via PySocks. |
| F12 | Corrigé | Validation complète du formulaire de config (bornes, JSON, URL, modèle de message). Rien n'est enregistré si une erreur est détectée. |
| F13 | Corrigé | PostgreSQL avec un pool par processus. Les erreurs remontent au lieu de renvoyer `None`. |
| F14 | Corrigé | Migrations numérotées, enregistrées dans `schema_migrations`, appliquées en une transaction sous verrou consultatif. |
| F15, F16 | Supprimé | Code Telegram retiré. |
| F17 | Corrigé | Payload structuré : le RSS utilise le vrai titre. |
| F18 | Corrigé | Logs parsés une fois par version du fichier (mtime/taille). Paramètres bornés. |
| F19 | Corrigé | `limit` borné à 1–500. Filtre par requête via son id (la sélection du filtre est aussi corrigée). |
| F20 | Corrigé | Allowlist lue une fois par lot. Pays des vendeurs en cache LRU. |
| Obsolescence | Corrigé | Python 3.13 (image), CI sur 3.12/3.13/3.14, `spawn` explicite. Bootstrap 5.3.9 et icons 1.13.2. APScheduler et python-telegram-bot supprimés. Clé `version:` du compose retirée. User-Agents mis à jour. Schéma initial à jour. |

### Point ouvert : API Vinted

Pendant le test de bout en bout du 2026-12-02, `GET https://www.vinted.fr/api/v2/catalog/items` a renvoyé **404**, avec les en-têtes de la v1 comme avec ceux de la v2. Les cookies de session sont pourtant obtenus normalement. Ce n'est pas une régression du refactor : l'endpoint privé utilisé par `pyVintedVN` semble avoir changé côté Vinted.

Tant que ce n'est pas résolu, le scraping ne remonte aucun item. L'erreur est loguée à chaque cycle, et le reste de l'application fonctionne. À faire : identifier le nouvel endpoint (inspecter les requêtes réseau de la page catalogue dans un navigateur, ou consulter l'upstream), puis adapter `pyVintedVN/settings.py` et `Items.parse_url`.

---

## 1. Sécurité

### S1 — Interface web sans authentification, exposée sur toutes les interfaces (Critique)

- `web_ui_plugin/web_ui.py:540` : `app.run(host="0.0.0.0", port=8000)`.
- `docker-compose.yml` publie `8000:8000` et `8080:8080` sur toutes les interfaces de l'hôte.
- Aucune route n'a de login, de token ou de session.

Impact : toute personne qui atteint le port 8000 (LAN, Wi-Fi public, VPS exposé sur Internet) peut :

- lire le **token du bot Telegram** en clair (`config.html:100`, attribut `value`) ;
- modifier toute la config : chat ID, modèle de message, proxys ;
- supprimer toutes les requêtes ;
- lire les logs.

Avec le token, l'attaquant contrôle entièrement le bot.

Correctif :

1. Binder sur `127.0.0.1` par défaut, et dans compose écrire `127.0.0.1:8000:8000`.
2. Ajouter une authentification (HTTP Basic minimum, mot de passe via variable d'environnement).
3. Ne jamais renvoyer le token au navigateur : afficher un champ masqué et ne le modifier que s'il est renseigné.

### S2 — Aucune protection CSRF (Haute)

Toutes les routes POST acceptent un simple formulaire : `/update_config`, `/remove_query/all`, `/clear_allowlist`, `/control/...`. Comme il n'y a pas d'authentification, le navigateur n'a même pas besoin d'un cookie.

Impact : n'importe quel site visité par l'utilisateur peut envoyer un POST vers `http://localhost:8000/update_config`. Il peut ainsi changer le chat ID (les notifications partent chez l'attaquant), injecter un proxy contrôlé, ou injecter du HTML (voir S4). Le DNS rebinding rend aussi la lecture possible.

Correctif : Flask-WTF/CSRFProtect, ou au minimum une vérification `Origin`/`Host` sur chaque POST.

### S3 — Bot Telegram ouvert à tous les utilisateurs Telegram (Haute)

`telegram_bot_plugin/telegram_bot.py:45-56` : les handlers ne vérifient pas que `update.effective_chat.id == telegram_chat_id`. Quiconque trouve le nom du bot peut exécuter `/remove_query all`, `/clear_allowlist`, `/add_query <url>`, etc.

Correctif : `filters.Chat(chat_id=int(chat_id))` sur chaque `CommandHandler`.

### S4 — XSS stockée dans l'interface web (Haute)

1. **Page logs** : `logs.html:155` insère `log.message` via `innerHTML` sans échappement. Plusieurs contenus atteignent les logs :
   - les URL de requêtes (`core.py:303`, `core.py:49`), qui viennent de Telegram (S3) ou du formulaire web (S2) ;
   - les 500 premiers caractères des réponses HTTP de Vinted (`pyVintedVN/requester.py:141-145`).

   Une requête `https://www.vinted.fr/catalog?search_text=<img src=x onerror=...>` exécute donc du JS dans le navigateur de l'admin.
2. **Banwords** : `config.html:428` construit les tags avec `innerHTML` à chaque chargement de la page. Une banword injectée via CSRF (S2) devient une XSS persistante.

Correctif : utiliser `textContent` et `createElement` au lieu de `innerHTML` pour toute donnée.

### S5 — Injection SQL via Telegram (Moyenne)

`db.py:165` : `f"... WHERE rn={rowid}"`, où `rowid` est l'argument brut de `/remove_query`. Un seul token sans espace suffit (`1/**/OR/**/...`). SQLite n'exécute qu'un seul statement, donc l'impact se limite à de l'injection booléenne aveugle. Elle reste exploitable par n'importe qui à cause de S3.

Correctif : requête paramétrée `WHERE rn=?`, et valider `isdigit()` avant l'appel.

### S6 — Injection HTML dans les messages Telegram (Moyenne)

`telegram_bot.py:263` envoie avec `parse_mode="HTML"`, mais `core.py:343` insère `item.title` et `item.brand_title` sans `html.escape`. Ces champs sont choisis par le vendeur. Un titre contenant `<` ou `&` fait rejeter le message par Telegram, et la notification est perdue. Un titre construit exprès peut aussi injecter des liens.

Correctif : `html.escape()` sur chaque valeur passée à `format()`.

### S7 — SSRF et proxys contrôlables (Moyenne, liée à S1/S2)

- `proxy_list_link` (`proxies.py:26`) est téléchargé côté serveur sans validation d'URL.
- Un proxy injecté voit toutes les destinations du scraper.

Correctif : passer par l'authentification et le CSRF ci-dessus, et restreindre le lien aux schémas `http`/`https`.

### S8 — Serveur de développement Flask en production (Basse)

`app.run()` utilise Werkzeug, que sa documentation déclare non adapté à la production. Correctif : `waitress` ou `gunicorn`.

### S9 — Chaîne d'approvisionnement (Basse)

| Point | Emplacement | Correctif |
| --- | --- | --- |
| Dépendances non épinglées (`flask`, `requests`…) | `requirements.txt` | Lock file (`pip-tools`/`uv`) avec hashes |
| CDN sans SRI (`integrity=`) | `base.html:7,8,281` | Ajouter SRI ou servir les assets en local |
| Image base non épinglée par digest | `Dockerfile:1` | `python:3.x-slim@sha256:...` |
| `image: ...:latest` + `pull_policy: always` | `docker-compose.yml` | Tag de version fixe |
| Actions GitHub épinglées par tag, pas par SHA | `.github/workflows/*` | Épingler par SHA |
| `dockerhub.yml` sans bloc `permissions:` | `.github/workflows/dockerhub.yml` | `permissions: contents: read` |

Bons points : le conteneur tourne en utilisateur non-root (`gosu`) avec `read_only: true`, la CI lance `pip-audit`, Dependabot est actif, et toutes les autres requêtes SQL sont paramétrées.

---

## 2. Fonctionnalité (bugs)

| # | Sévérité | Emplacement | Problème | Effet |
| --- | --- | --- | --- | --- |
| F1 | Haute | `vinted_notifications.py:58-65` | `item_extractor` (et `dispatcher_function`) n'attrape que `KeyboardInterrupt`. Une exception (JSON invalide de `get_user_country`, `KeyError` dans `message_template.format`, item sans photo…) tue le processus. Le moniteur ne surveille que Telegram et RSS. | Plus aucune notification, sans erreur visible, jusqu'au redémarrage du conteneur. |
| F2 | Haute | `rss_feed.py:82` | `self.max_items` est une `str`. `len(...) > "100"` lève `TypeError` à chaque item. | `rss_max_items` est ignoré : le flux grossit sans limite (fuite mémoire) et une erreur est loguée à chaque item. |
| F3 | Haute | `core.py:106` | `query_name[0] is None` : `query_name` est `None` ou une `str`. Si la requête n'a ni nom ni `search_text` (filtres seuls), on obtient `TypeError: 'NoneType' object is not subscriptable`. | `/queries`, `/add_query` et `/remove_query` plantent sur Telegram. |
| F4 | Moyenne | `core.py:343-361` | L'item est inséré en base même si l'envoi Telegram échoue ensuite. | Notification perdue définitivement (cas fréquent avec S6). |
| F5 | Moyenne | `vinted_notifications.py:68-77` | Le dispatcher pousse dans `rss_queue` et `telegram_queue` même si le plugin est arrêté. | Files non bornées : fuite mémoire. Au démarrage du plugin, tout l'historique arrive d'un coup. |
| F6 | Moyenne | `pyVintedVN/items/item.py:84` + `core.py:301` | `is_new_item(minutes=20)` est codé en dur. | Si `query_refresh_delay` dépasse 1200 s, des items sont ratés. |
| F7 | Moyenne | `pyVintedVN/items/item.py:43,51` | `data["photo"]["url"]` sans garde. | Un item sans photo fait échouer toute la requête. |
| F8 | Moyenne | `core.py:298-303` | Une exception sur une requête interrompt la boucle. | Les requêtes suivantes ne sont pas scrapées pendant ce cycle. |
| F9 | Moyenne | `core.py:404`, `pyVintedVN/requester.py:124` | `requests.get` sans `timeout`. | Le scraper peut se bloquer indéfiniment. |
| F10 | Moyenne | `web_ui.py:28` | `check_version()` fait un appel HTTP à GitHub à **chaque rendu de page**, sans timeout ni cache. | Interface lente, ou bloquée hors ligne. Risque de rate-limit GitHub. |
| F11 | Moyenne | `proxies.py:261` | Un proxy sans schéma devient `{"https": "https://ip:port"}`. Les proxys HTTP standard attendent `http://` pour le CONNECT. | Les proxys sans schéma cassent le HTTPS. |
| F12 | Moyenne | `web_ui.py:305-342` | Aucune validation des entiers ni du JSON (`query_refresh_delay`, `items_per_query`, `user_agents`, `default_headers`). | Une saisie invalide plante le scraper au démarrage. |
| F13 | Moyenne | `db.py` (partout) | SQLite est ouvert par 5+ processus sans `timeout` ni WAL. Les erreurs sont avalées par `print_exc()`, qui renvoie `None`. | `database is locked` provoque `int(None)` et le crash d'un processus. |
| F14 | Basse | `vinted_notifications.py:205-210` | `f.startswith(current_version)` : `"1.0.5"` correspond aussi à `1.0.5.1_…`, `1.0.5.2_…`. L'ordre de `os.listdir` est arbitraire. | Des migrations peuvent être sautées. Sans effet aujourd'hui (simples bumps), mais c'est un piège pour toute vraie migration. |
| F15 | Basse | `telegram_bot.py:36,255` | Deux instances `Bot`, avec `async with self.bot` à chaque message (init et shutdown du client HTTP à chaque envoi). | Lenteur, et flood control atteint plus vite. Utiliser `self.app.bot`. |
| F16 | Basse | `vinted_notifications.py:93` | `asyncio.run(LeRobot(queue))` : `LeRobot(...)` n'est pas une coroutine. Ça ne fonctionne que parce que `run_polling()` bloque dans `__init__`. | `ValueError` à l'arrêt. Fragile. |
| F17 | Basse | `rss_feed.py:61-68` | Le titre RSS est extrait en cherchant `"🆕 Title : "`. | Avec un modèle de message personnalisé, tous les items s'appellent « New Vinted Item ». |
| F18 | Basse | `web_ui.py:473-489` | `/api/logs` lit tout le fichier (jusqu'à 10 Mo) à chaque rafraîchissement automatique. `int()` sur les paramètres sans garde (erreur 500). | CPU et I/O inutiles. |
| F19 | Basse | `web_ui.py:235` | `limit` n'est pas borné. Une valeur négative revient à « pas de limite » en SQLite. | Page items très lourde. |
| F20 | Basse | `core.py:330-332` | `db.get_allowlist()` est appelé 2 fois par item, et `get_user_country` fait 1 requête HTTP par item. | Rate-limit Vinted (429) rapide avec l'allowlist activée. |

Il n'y a aucun test automatisé. La CI se limite à `ruff`, `black` et `pip-audit`.

---

## 3. Obsolescence

| Élément | État actuel | Constat | Action |
| --- | --- | --- | --- |
| Python (Docker) | `python:3.11-slim` | Correctifs de sécurité seulement. **Fin de vie en octobre 2027**, soit ~10 mois. | Passer en 3.13. |
| Matrice CI | 3.11, 3.12 | Ne teste ni 3.13 ni 3.14. Python 3.14 change la méthode `multiprocessing` par défaut sur Linux (`forkserver`), ce qui modifie le comportement des processus. | Ajouter 3.13 et 3.14, et forcer explicitement `multiprocessing.set_start_method`. |
| Bootstrap CSS/JS | `5.3.0-alpha1` (2022) | Version **alpha** en production. | Dernière 5.3.x stable, avec SRI. |
| bootstrap-icons | `1.10.3` | Ancienne. | Dernière 1.x. |
| `docker-compose.yml` | `version: '3.8'` | Attribut obsolète : Compose v2 affiche un avertissement. | Supprimer la ligne. |
| User-Agents par défaut | Chrome 122/123, Firefox 111 (2024) | Plus de 2 ans de retard, donc plus facilement repérés comme bots par Vinted. `rv:112.0` est incohérent avec `Firefox/111.0`. | Mettre à jour, ou les générer dynamiquement. |
| `python-telegram-bot>=21.6` | Non borné | Une future version majeure peut casser le code sans prévenir. | Épingler `<23` (ou la version majeure testée). |
| `apscheduler>=3.10` | Non borné | APScheduler 4 change totalement l'API. Une montée de version non contrôlée cassera le scheduler. | Épingler `<4`. |
| API Vinted | `/api/v2/catalog/items` + cookie via `HEAD` | API non officielle, dépendante de l'anti-bot de Vinted. C'est le risque n°1 de casse fonctionnelle. Le code ne gère ni Cloudflare ni Datadome. | Surveiller les 401/403, et isoler `pyVintedVN` pour pouvoir le remplacer. |
| `initial_db.sql` | Version `1.0.3` | Une nouvelle installation rejoue 5 migrations. | Régénérer le schéma initial à la version courante. |

---

## 4. Priorités recommandées

1. **Immédiat** : binder l'UI sur `127.0.0.1` dans compose (S1), filtrer le chat ID du bot (S3), échapper les logs et les banwords (S4).
2. **Court terme** : authentification et CSRF (S1, S2), requête paramétrée (S5), `html.escape` dans les messages (S6), try/except dans les boucles des processus (F1), cast `int` de `rss_max_items` (F2), correction de F3.
3. **Moyen terme** : timeouts HTTP, cache de `check_version`, WAL SQLite, lock file des dépendances, Python 3.13, Bootstrap stable.
4. **Fond** : ajouter des tests (`pytest`) au moins pour `core.process_query`, `contains_banwords`, `Items.parse_url` et les migrations.
