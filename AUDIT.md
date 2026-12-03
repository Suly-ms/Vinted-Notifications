# Audit du dépôt Vinted-Notifications

- Date : 2026-12-02
- Version auditée : `2.0.0` (branche `refactor/ntfy-postgres-audit`, commit `2c1dcc6`)
- Audit précédent (v1.0.5.4) : dans l'historique git, fichier `AUDIT.md` du commit `2c1dcc6`. Tous ses points sont corrigés, sauf ceux repris ci-dessous.
- Périmètre : code Python, templates, Dockerfile, docker-compose, CI GitHub Actions, migrations.
- Méthode : relecture du code, puis vérifications réelles :
  - `ruff`, `black` et `pip-audit` ;
  - 70 tests `pytest`, dont l'intégration PostgreSQL 18 ;
  - test de bout en bout avec `docker compose` et un serveur ntfy local ;
  - script de reproduction pour le bug D1.

Échelle de sévérité : **Critique** > **Haute** > **Moyenne** > **Basse**.

---

## 0. Ce qui ne marche pas

Constaté en exécutant l'application, pas seulement en lisant le code.

> **Mise à jour du 2026-12-02 : D1 et D2 sont corrigés** (non commité, sur la branche `refactor/ntfy-postgres-audit`).
>
> - **D1** : la recherche passe par `https://api.vinted.<tld>/svc-catalogue/items`.
>   - Session anonyme : cookie `access_token_web` + en-tête `X-Anon-Id`, obtenus en chargeant la page d'accueil.
>   - Filtres renommés en `attribute_ids[...]`, `time=now` envoyé, items sponsorisés ignorés.
>   - L'API ne fournit plus d'horodatage : un item est « nouveau » si son id n'a jamais été vu pour cette requête (table `seen_items`, migration `002`). La première passe d'une requête enregistre les annonces existantes sans notifier.
>   - Vinted renouvelle ses résultats par paliers, souvent avec plus de 20 nouveautés d'un coup : `items_per_query` passe par défaut à 96 (le maximum).
>   - Vérifié en réel sur vinted.fr : 80 notifications ntfy reçues (titre, prix, marque, taille, lien, photo), et l'allowlist pays fonctionne.
> - **D2** :
>   - Les processus s'arrêtent par `multiprocessing.Event` et ne quittent jamais pendant un `Queue.get()`.
>   - Si un processus meurt anormalement (crash, kill, délai d'arrêt dépassé), le superviseur remplace les files qu'il touchait et redémarre les processus qui y sont attachés.
>   - Vérifié par 4 tests (cycles Stop/Start, processus tué en plein `get()`, processus qui ignore l'arrêt) et en réel : Stop/Start ntfy, puis 20 nouvelles notifications reçues.
>   - Arrêt du conteneur propre en ~1 s (`stop_grace_period: 40s` ajouté au compose).
>
> **RSS supprimé** (à la demande, le 2026-12-02) : D3, S4 et F4 n'ont plus d'objet. Les paramètres `rss_*` sont supprimés par la migration `003`, et `feedgen` est retiré.
>
> **Constructeur de recherche** (2026-12-02) : les recherches se créent dans l'interface (mots-clés, pays, marques avec autocomplétion, prix, état). Le collage d'URL Vinted est supprimé. L'autocomplétion utilise `www.vinted.<tld>/api/v2/brands` (non documenté, vérifié en réel). Les filtres marque, état et prix ont été vérifiés en réel sur vinted.fr.
>
> **Frais et pays vendeurs** (2026-12-02) : le prix max d'une recherche s'applique au total (prix + frais de protection acheteur, lus dans `total_item_price`/`service_fee`). La livraison n'est pas exposée par Vinted et n'est pas comptée. Filtre « pays des vendeurs » par recherche. Bug corrigé : la recherche du pays vendeur renvoyait 401 quand la session était sur un autre site que vinted.fr.
>
> Le tableau ci-dessous décrit l'état **avant** ces correctifs. D4 et D5 restent ouverts.

| # | Sévérité | Problème | Constat | Effet |
| --- | --- | --- | --- | --- |
| D1 | **Critique** | **Le scraping Vinted ne renvoie aucun item.** | `GET https://www.vinted.fr/api/v2/catalog/items` renvoie **404** (page HTML), avec les en-têtes de la v1 comme avec ceux de la v2. Les cookies de session (`access_token_web`, `_vinted_fr_session`, `__cf_bm`…) sont pourtant obtenus normalement. Endpoint défini dans `pyVintedVN/settings.py:3`. | Aucune notification. L'application tourne « à vide » : `Error scraping query N: HTTPError('404 …')` à chaque cycle. Ce n'est pas une régression de la v2 : l'API privée de Vinted a changé. |
| D2 | **Haute** | **Après un Stop puis Start de ntfy ou du RSS, plus aucune notification n'est livrée.** | Reproduit 5 fois sur 5 : un consommateur arrêté par `terminate()` pendant `Queue.get(timeout=1)` laisse le verrou de lecture de la `multiprocessing.Queue` acquis. Le processus relancé ne lit alors plus jamais la file. Code : `vinted_notifications.py:158-161` (`_stop` → `terminate()`), files créées une seule fois en `:131-132`. | Le bouton Stop/Start du tableau de bord casse les notifications **sans aucune erreur** jusqu'au redémarrage du conteneur. Même risque quand le superviseur relance un processus cœur mort brutalement (`:182`) : `item_extractor` et `dispatcher` consomment aussi des files. |
| D3 | ~~Moyenne~~ Sans objet (RSS supprimé) | Changer le port RSS n'a pas d'effet visible. | `rss_port` n'est lu qu'au démarrage du processus RSS (`rss_feed_plugin/rss_feed.py:80`). Le compose ne publie que `8080` (`docker-compose.yml:35`). | Le nouveau port n'est appliqué qu'après Stop/Start (qui déclenche D2), et il reste inaccessible sous Docker. Sur ta machine, le port 8080 de l'hôte est déjà pris par un autre service, donc `docker compose up` échoue tel quel. |
| D4 | Moyenne | Import SQLite jamais exécuté. | `scripts/import_sqlite.py` n'a aucun test et n'a pas été lancé sur une vraie base 1.x. | Migration des données existantes non garantie. |
| D5 | Basse | Dépôt pas encore poussé sur Gitea. | Le connecteur Gitea MCP répond 502, et l'URL du dépôt n'a pas été fournie. | Le code n'existe qu'en local, sur la branche `refactor/ntfy-postgres-audit`. |

Correctifs proposés :

- **D1** : relever le nouvel endpoint dans l'onglet réseau d'un navigateur sur la page catalogue, puis adapter `Urls` et `Items.parse_url`. Ajouter un test de contrat qui échoue si l'API renvoie autre chose que du JSON contenant `items`.
- **D2** : ne plus tuer les consommateurs. Passer un `multiprocessing.Event` d'arrêt que la boucle vérifie entre deux `get(timeout=1)`, avec `join(timeout)`, et `terminate()` seulement en dernier recours. En plus, recréer la file du plugin à chaque redémarrage : le dispatcher la reçoit alors via une file de contrôle, ou on passe à une architecture mono-processus asyncio.
- **D3** : publier un port RSS fixe dans le conteneur, rendre `rss_port` non modifiable sous Docker, et relancer le processus RSS quand le port change (après correction de D2).

---

## 1. Sécurité

| # | Sévérité | Emplacement | Problème | Correctif |
| --- | --- | --- | --- | --- |
| S1 | Moyenne | `web_ui_plugin/web_ui.py:81` | **HTTP Basic sur HTTP en clair.** Le mot de passe circule en base64 à chaque requête. Correct sur `127.0.0.1`, mais dangereux si quelqu'un publie le port 8000 sur le réseau sans TLS. | Documenté dans SECURITY.md. Ajouter un service Caddy optionnel (TLS automatique) dans le compose, ou refuser les requêtes non-loopback sans `X-Forwarded-Proto: https`. |
| S2 | Moyenne | `web_ui_plugin/web_ui.py:81` | **Aucune limitation des tentatives de connexion.** Le mot de passe peut être forcé par essais successifs si l'UI est exposée. | Compteur d'échecs par IP avec délai croissant, ou délégation à un reverse proxy (fail2ban, Crowdsec). |
| S3 | ~~Basse~~ Corrigé (front Vue, CSP `script-src 'self'`) | `web_ui_plugin/web_ui.py:59` | La CSP autorisait `'unsafe-inline'` pour les scripts (scripts inline dans les templates). Une future faille d'injection HTML redeviendrait exploitable. | Sortir le JS dans `static/js/*.js`, puis CSP `script-src 'self'`. |
| S4 | ~~Basse~~ Sans objet (RSS supprimé) | `rss_feed_plugin/rss_feed.py:79` | Flux RSS sans authentification. Il révèle les recherches et les articles suivis. | Token secret dans l'URL du flux (`/?token=…`) vérifié en temps constant. |
| S5 | Basse | `ntfy_plugin/ntfy.py:63` | Sur ntfy.sh public, la confidentialité repose sur le nom du topic (20 caractères hex aléatoires, ~80 bits). Correct, mais le serveur public voit tout le contenu. | Recommander un serveur auto-hébergé ou un token avec topic réservé (déjà dans SECURITY.md). |
| S6 | Basse | `db.py:22-23` | Identifiants par défaut `vinted:vinted@localhost` dans le code, si `DATABASE_URL` est absente. | Échouer au démarrage si `DATABASE_URL` n'est pas définie. |
| S7 | Basse | `vinted_notifications.py:205-211` | Sans `WEB_UI_PASSWORD`, le mot de passe généré est affiché sur stdout, donc dans `docker logs`. Le compose impose la variable, mais une exécution hors Docker l'affiche. | Acceptable, et documenté. Option : l'écrire dans un fichier `0600`. |
| S8 | Basse | `proxies.py:42` | `proxy_list_link` peut viser un service interne en http(s) (SSRF limité, réponse non renvoyée, derrière auth et CSRF). | Refuser les IP privées et loopback après résolution DNS. |
| S9 | Basse | `pyVintedVN/requester.py:96`, `ntfy_plugin/ntfy.py:87` | 200 caractères des réponses Vinted et ntfy sont écrits dans les logs (affichés sans risque, en texte). | Limiter à la ligne de statut, ou passer au niveau DEBUG. |
| S10 | Basse | `web_ui_plugin/web_ui.py:42` | Sans `FLASK_SECRET_KEY`, la clé change à chaque redémarrage de l'UI : sessions et tokens CSRF invalidés (erreur 400 sur un formulaire ouvert avant le redémarrage). | Générer et persister la clé en base au premier démarrage. |

Bons points vérifiés en réel :

- 401 sans identifiants, 400 sans token CSRF ;
- en-têtes CSP, `X-Frame-Options` et `nosniff` présents ;
- le token ntfy n'est jamais renvoyé au navigateur ;
- URL de requête hors Vinted refusée ;
- SQL entièrement paramétré ;
- conteneur non-root avec système de fichiers en lecture seule ;
- PostgreSQL non publié ;
- `pip-audit` sans vulnérabilité connue.

---

## 2. Fonctionnalité

| # | Sévérité | Emplacement | Problème | Effet |
| --- | --- | --- | --- | --- |
| F1 | ~~Critique~~ Corrigé | voir D1 | Endpoint Vinted en 404. | Corrigé : API `svc-catalogue`, détection par id. |
| F2 | ~~Haute~~ Corrigé | voir D2 | Verrou de `multiprocessing.Queue` perdu quand un consommateur est tué. | Notifications coupées en silence après Stop/Start ou après le redémarrage d'un processus. |
| F3 | Moyenne | `core.py` (`clear_item_queue`) | L'item est enregistré **avant** l'envoi. Si ntfy est indisponible plus de ~1 min (6 tentatives), la notification est perdue définitivement, avec seulement une ligne de log. | Perte silencieuse pendant une panne réseau. Correctif : table `outbox` (en attente / envoyé) relue par le processus ntfy. |
| F4 | ~~Moyenne~~ Sans objet (RSS supprimé) | `rss_feed_plugin/rss_feed.py:34` | Flux RSS uniquement en mémoire. | Flux vide après chaque redémarrage ou Stop/Start. Correctif : construire le flux depuis la table `items`. |
| F5 | Moyenne | `migrations/001_initial.sql` | Aucune purge de la table `items`. | Croissance illimitée de la base. Correctif : paramètre de rétention (en jours) et `DELETE` périodique. |
| F6 | Moyenne | `vinted_notifications.py:131-132` | Notifications dropées quand une file atteint 1000 (ntfy lent ou bloqué par D2). | Perte loguée, mais seulement en WARNING. |
| F7 | Basse | `web_ui_plugin/web_ui.py:503` | Le cache des logs est invalidé à chaque écriture. Avec l'auto-refresh et une app qui logue toutes les secondes, jusqu'à 10 Mo sont reparsés à chaque requête. | CPU inutile. Correctif : lire seulement la fin du fichier (`seek`). |
| F8 | Basse | `core.py:150-189` | Le cache des pays vendeurs est par processus et perdu au redémarrage. Un 429 sur les deux endpoints renvoie `XX`, qui est **autorisé**. | Sous rate-limit, l'allowlist laisse passer des vendeurs hors liste. |
| F9 | ~~Basse~~ Sans objet (front Vue) | `web_ui_plugin/templates/base.html` | Le token CSRF était injecté par JavaScript. Le front est maintenant une application Vue : le token vient de `GET /api/session` et part dans l'en-tête `X-CSRF-Token`. | Sans JS, tous les formulaires renvoient 400. Correctif : champ caché rendu côté serveur. |
| F10 | Basse | `vinted_notifications.py:174` | Le superviseur interroge la base toutes les 5 s, et le dispatcher relit les statuts toutes les 5 s. | Jusqu'à ~10 s entre « Start » et les premières notifications ; les items arrivés entre-temps ne sont pas envoyés. |
| F11 | Basse | `core.clear_item_queue` | Sans horodatage dans l'API, une annonce est « nouvelle » quand son id n'a jamais été vu pour la requête. Une annonce ancienne qui remonte dans le tri (remontée payante, baisse de prix) est notifiée une fois. Les ids non revus depuis 30 jours sont oubliés. | Quelques notifications d'annonces anciennes. |
| F12 | Basse | `pyVintedVN/requester.py` | L'API `svc-catalogue` est privée et non documentée. Hôte `.com` (`api.www.vinted.com` ou `api.vinted.com`) et noms de `price_from`/`price_to`/`currency` non vérifiés en réel (seul vinted.fr l'a été). | Filtres de prix ou domaine .com possiblement ignorés. |

Couverture de tests manquante : boucle du scraper, superviseur (redémarrages, Stop/Start, qui aurait détecté D2), logique de retry du `Requester`, script d'import, rendu de toutes les pages avec données réelles.

Exploitation : pas de sauvegarde PostgreSQL prévue. Il faudrait au moins documenter `pg_dump` ou ajouter un service de backup au compose.

---

## 3. Obsolescence

| Élément | État actuel | Constat | Action |
| --- | --- | --- | --- |
| API Vinted (`pyVintedVN`) | `api.vinted.<tld>/svc-catalogue/items` | Migrée (D1). API privée qui change sans préavis. Le client utilise `requests`, dont l'empreinte TLS est facilement reconnue comme un bot. | Surveiller les erreurs « Vinted API … answered HTTP ». Envisager `curl_cffi` (imitation TLS/HTTP2 de Chrome). |
| GitHub Actions | checkout v4, setup-python v5, docker/* v3/v5/v6 | Épinglées par SHA, mais sur d'anciennes versions majeures : checkout v7, setup-python v7, build-push v7, metadata v6, login/buildx/qemu v4 existent. Les anciennes majeures tournent sur des runtimes Node plus anciens, voués à être retirés des runners. | Accepter les PR Dependabot de montée de version majeure après vérification. |
| Image Postgres de la CI | `postgres:18-alpine` (`.github/workflows/linter.yml:25`) | Pas épinglée par digest, contrairement au compose. | Épingler par digest. |
| PySocks | 1.7.1 (2019) | N'est plus maintenu. | Passer à `httpx[socks]` ou `curl_cffi`, qui gèrent SOCKS nativement. |
| ~~Bootstrap (vendored)~~ Corrigé | 5.3.9 / icons 1.13.2 | Remplacé par le front Vue (Tailwind + daisyUI + bootstrap-icons via npm), suivi par Dependabot (`/frontend`). | — |
| User-Agents | Chrome 142, Firefox 145, Safari 26 (`migrations/001_initial.sql:67`) | Codés en dur : ils vieilliront comme ceux de la v1. Modifiables dans l'UI. | Les mettre à jour à chaque release, ou les dériver de la version de `curl_cffi`. |
| `github_url` | `https://github.com/Suly-ms/Vinted-Notifications` (`migrations/001_initial.sql:54`) | Pointe vers le fork GitHub. Après le passage à Gitea, la vérification de version ne trouvera plus de release. | Le rendre configurable vers Gitea (`/api/v1/repos/{owner}/{repo}/releases/latest`), ou le désactiver. |
| Python | 3.13 (image), CI 3.12–3.14 | À jour (fin de vie de 3.13 : octobre 2029). | — |
| PostgreSQL | 18 | À jour. | — |
| Flask, waitress, psycopg, requests | Versions de décembre 2026 | À jour, épinglées, suivies par Dependabot. | — |

---

## 4. Priorités recommandées

1. ~~**Bloquant**~~ : D1 et D2 sont corrigés (voir section 0).
2. **Court terme** :
   - F3 : table `outbox` pour ne plus perdre de notifications.
   - Tester le script d'import (D4).
   - Pousser sur Gitea (D5).
3. **Moyen terme** : TLS et limitation des tentatives de connexion (S1, S2), rétention des items (F5), sauvegardes, `curl_cffi`, montée de version majeure des GitHub Actions.
4. **Fond** : simplifier en un seul processus asyncio. Cela supprime toute la classe de bugs D2/F6/F10 et réduit la RAM d'environ 4 fois.
