# Gestion Éclairée

Django 5.2 / Python 3.14 (uv). Analyse des dépenses publiques à partir des exports
Chorus Pro (CPRO), ODA et BUDAT. Pipeline ETL bronze/silver/gold + front DSFR.

## Commandes

- Tests : `uv run pytest --no-migrations tests`
  - ciblé : `uv run pytest --no-migrations tests/chemin/test_x.py::test_y`
  - couverture : `uv run pytest --cov=gesec --cov-report html --no-migrations tests`
- Lint/format (corrige) : `uv run ruff format; uv run ruff check --fix`
- Vérification (lecture seule) : `uv run ruff format --check; uv run ruff check; uv run ty check`
- Django : `uv run ./manage.py <commande>` (migrate, shell, launch_pipeline...)
- Pipeline complet : `uv run ./manage.py launch_pipeline [--ministere <code>]`
- Classification GM : `uv run ./manage.py classify_gm [--ministere <code>] [--date-min <iso>] [--date-max <iso>]`
  (étape indépendante du launcher : appelle le LLM Albert, écrit `gesec_facture_gm_pred`).
  Sans `--n`, classe tout le périmètre éligible ; `--batch-size` borne les lots lus/écrits.
- Méta-table BUDAT : `uv run ./manage.py build_meta_budat`
  (rejoue `gold.meta_budat` seul ; à lancer après `classify_gm` pour propager les prédictions)
- Extraction PDF non DEMAT : `uv run ./manage.py extract_pdf [--mode new|retry|reprocess|all] [--error-type <type>]... [--limit N] [--workers-md 5] [--workers-extract 5] [--concurrency-pdf4llm 1] [--max-pages 50] [--id-cpro ID]... [--force-ocr] [--dry-run]`
  (PDF4LLM + routage OCR pymupdf4llm ; défaut LightOn `openweight-ocr` ;
  `new` ne reprend que les factures jamais tentées, `retry` les erreurs (`--error-type` répétable),
  `reprocess` toutes les lignes existantes ; `--workers-md` borne les workers Markdown,
  `--workers-extract` les appels LLM d'extraction, `--concurrency-pdf4llm` les extractions natives CPU ;
  PDF au-delà de `--max-pages` marqués `too_large` et ignorés)
  (bronze persistant `bronze_extract_pdf` ; Markdown mis en cache sous
  `cpro/extract_pdf/facture_{id_cpro}/{nom_pdf}.md` dans le storage configuré ;
  le run affiche en continu l'état de la file via le postfix tqdm :
  queue_size et compteurs par statut)
- Extraction XML : `uv run python -m gesec.data.processors.cpro.pivots_xml -i <in> -o <out>`
- Téléchargement CPRO en masse (prod, via `scalingo_download.sh <jsessionid> <app> [--mode ej|reference] [--skip-tuples N]`) :
  - mode `ej` (défaut) : `build_download_list_from_storage` construit la liste (EJ, SERVICES)
    triée par date depuis le dernier `budat/export_augdt_*.csv` du storage ;
  - mode `reference` : `build_missing_reference_download_list --from-storage` construit la liste
    (FACTURE_NUM, FACTURE_MONTANT) des références de l'augdt absentes de `gesec_facture`, et
    `download_cpro` la cherche avec `--ignore-payment-state` (factures manquantes pas
    forcément en « Mise en paiement ») ;
  - dans les deux modes, `download_cpro` télécharge la liste (export CSV toujours
    retéléchargé, re-sauvegardé seulement si le md5 diffère de l'ETag S3 ; boucle de zips
    sautée quand tous les `facture_<id>.zip` de l'export sont déjà présents) ; liste vide
    (mode reference sans facture manquante) : aucun fichier écrit, téléchargement sauté
- Synthèse BUDAT (lecture seule, JSON) : `uv run python scripts/synthese_budat.py <ENV_VAR> <annee>`
  (`<ENV_VAR>` nomme la variable d'env portant l'URL de la base, ex. `PROD_DB_URL` ;
  `<annee>` sélectionne l'année BUDAT ; sortie JSON sur stdout, tableaux en tableaux
  de tableaux)
- Serveur MCP (HTTP local) : `MCP_BASE_API_URL=<url> MCP_PORT=9000 uv run --package mcpserver python -m mcpserver.server`
  (`MCP_PORT` défaut `9000` ; en prod, process `mcp` du Procfile, port via `MCP_PORT`)
  Authentification : OAuth2 — Django fait serveur d'autorisation (DOT, PKCE S256,
  scope `data`, pas de DCR : clients pré-enregistrés créés dans l'admin Django) ; le
   process `mcp` forwarde le Bearer tel quel vers `/api/` (permission par défaut :
   `gesec.api_access`). Voir `docs/adr/0008`.
- Inspection MCP : `npx @modelcontextprotocol/inspector --url http://127.0.0.1:9000/mcp`
  (flux OAuth : discovery RFC 9728/8414 → authorize + PKCE avec client pré-enregistré)
- Test de bout en bout du MCP avec un client OpenCode local (Django + MCP + flux OAuth
  complet) : suivre `docs/test-mcp-opencode-local.md`
- Recette de bout en bout : `./test_recette.sh` (ENV_FILE=../gesec-recette.env)

## Architecture

- `gesec/data/pipeline/layer_1_bronze/` : ingestion brute CSV/XML vers la base
- `gesec/data/pipeline/layer_2_silver/` : normalisation, mapping services → ministères
- `gesec/data/pipeline/layer_3_gold/` : tables métier `Facture` / `FactureLigne`
- `gesec/data/classify_gm/` : classification GM (LLM) hors launcher ; référentiel,
  prompts, client Albert, orchestration `gold.py` (`gesec_facture_gm_pred`)
- `gesec/data/extract_pdf/` : extraction lignes et objet facture depuis PDF non DEMAT (PDF4LLM + LLM)
- `gesec/data/pipeline/launcher.py` : orchestration des 3 couches
- `gesec/data/processors/cpro/` : lecture Factur-X / pivots XML
- `gesec/data/sync/` : listes et téléchargement des exports CPRO
- `gesec/front/` : vues, auth OIDC, rate limiting, templates DSFR
- `gesec/front/oauth.py` : validateur OAuth (audience RFC 8707 + utilisateurs inactifs),
  rate limiting `/oauth/` ; le modèle client `OAuthApplication` est dans `gesec/common/models.py`
- `gesec/front/api/` : routes `/api` authentifiées par jeton OAuth2 (Bearer),
  permission par défaut `gesec.api_access` (globale, déclarée dans
  `User.Meta.permissions` ; 401 sans jeton, 403 sans la permission) sur toutes les
  routes `/api/` dont `/api/healthcheck` ;
  `GET /api/meta-budat/` (route unique : lignes, ou agrégats si `group_by`/`agg`
  présent — filtres django-filter, tri, plafond dur 25 lignes, 400 si champ
  inconnu ; en mode agrégat `ordering` accepte les agrégats ex. `-sum_montant`),
  rate limit global 200 requêtes/jour sur toutes les routes `/api/` (429 +
  `Retry-After`, `ApiRateLimitMiddleware`),
  `GET /api/meta-budat/schema/` (allowlists) — modèle non géré `MetaBudat` ;
  exposés aux agents via les outils MCP `meta_budat_query` /
  `meta_budat_schema`. Voir `docs/adr/0009`.
- `gesec/common/models.py` : `BaseModel` ; `gesec/models.py` ré-exporte les modèles
- `mcpserver/` : serveur MCP streamable-HTTP, membre du workspace uv
- `tests/` : miroir de `gesec/` ; factories dans `tests/factories/`

## Vocabulaire

- `CONTEXT.md` : glossaire métier (termes canoniques et libellés sources). Le
  consulter avant de nommer du code, des modèles ou des champs ; le mettre à
  jour dès qu'un terme est tranché.
- `docs/adr/` : décisions structurantes, numérotées. En créer un pour tout
  choix difficilement réversible, surprenant sans contexte et issu d'un
  arbitrage.

## Conventions

- Double quotes, 120 colonnes (ruff), aucun commentaire.
- Tous les fichiers se terminent par un newline, sauf les fichiers de données (CSV, exports...).
- isort : future > stdlib > django > tiers > pandas > first-party > local.
- Migrations exclues de ruff et de ty.
- Nouveau modèle : définir dans l'app puis le ré-exporter dans `gesec/models.py`.
- Processors : pandas/SQLAlchemy (écritures avec `chunksize`) ; modèles Django pour le front.
- Aucun secret, donnée sensible ou à caractère personnel dans les fichiers
  commités (code, docs, ADR, AGENTS.md, README.md...). Toléré dans les plans,
  qui ne sont pas commités.

## Typage

Vérification : `uv run ty check` (inclus dans le lint). Aucun diagnostic toléré.

- Annoter aux frontières : signatures (paramètres et retour), champs de
  modèles, constantes de module.
- Laisser l'inférence sur les locales : variables de boucle, compréhensions,
  expressions et résultats d'appels évidents.
- N'annoter une locale que pour lever une ambiguïté (`dict`/`list`/`set` vides,
  `json.loads`, `**kwargs` pydantic, retours pandas/SQLAlchemy) ou quand
  l'inférence trompe.
- `-> None` explicite sur les fonctions sans retour.
- Structures explicites : `dict[str, X]`, `list[X]`, `TypedDict` pour les formes
  stables, `Literal` pour les vocabulaires fermés. Jamais de `dict` ou `list` nus.
- Paramètres lus : `Sequence[X]` / `Iterable[X]` plutôt que `list[X]` (invariance).
- `Any` réservé aux frontières non typables (CSV/XML/JSON, `**kwargs` pydantic) ;
  jamais en retour d'une fonction métier.
- Préférer `typing.cast` ciblé ou une garde runtime à `ty: ignore`.

## Commits

Format [Conventional Commits](https://www.conventionalcommits.org/) : les types restent en
anglais (compatibilité outillage), le reste du message est en français.

```
<type>(<scope>): <résumé>

Corps : le pourquoi d'abord, puis le quoi. Puces acceptées.
```

- Types : `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `style`, `chore`, `build`, `ci`.
- Scope optionnel, court, en snake_case : `cpro`, `factur_x`, `oda`, `budat`, `pipeline`,
  `models`, `front`, `auth`, `tests`.
- Résumé impératif présent, minuscule après le `:`, sans point final, ≤ 72 caractères.
- Corps obligatoire dès que le pourquoi n'est pas évident : cause du bug, contrainte,
  choix écartés. Décrire aussi les changements non triviaux du diff.
- Un commit = un changement atomique. Interdits : `ruff`, `WIP`, `Fix imports`.
  Le formatage seul se fond dans le commit fonctionnel ; isolé, il devient `style: ...`.
- Footer `Refs: #<n>` si une issue est concernée.

Exemples :

```
feat(cpro): gère les extractions partielles de Factur-X

extract_factures interrompait tout le lot dès qu'un PDF embarqué manquait,
ce qui bloquait les runs sur des archives incomplètes. Le traitement logge
désormais l'échec fichier par fichier et poursuit avec les suivants.

Refs: #42
```

```
fix(models): rend le champ gm nullable

La contrainte unique sur gm échouait sur les factures sans engagement.
```

## Tests

- Toujours `--no-migrations` (pytest-django).
- `test.env` chargé automatiquement ; premier run : téléchargement encodeur tiktoken.
- Fixtures : `s3_client` (moto), `admin_client` ; factories pytest-factoryboy.
- Postgres requis (DATABASE_URL de `test.env`).

## Environnement

- `ENV_FILE` force l'env chargé ; défaut `../gesec.env`.
- Trois bases configurées (voir `docs/adr/0010-trois-bases-de-donnees.md`) :
  `DATABASE_URL` = base applicative de
  l'API Django (alias `default`, users, OAuth, sessions, `SftpIngestState`) ;
  `DATA_DATABASE_URL` = base des données du pipeline (alias `data`,
  bronze/silver/gold) ; `SFTP_DATABASE_URL` = base dédiée aux tables `sftp_*`
  de `ingest_sftp` (alias `sftp`). Repli sur `DATABASE_URL` si absent
  (dev/test). Le pipeline (SQLAlchemy/psycopg) cible toujours `data`, sauf
  `ingest_sftp` qui cible `sftp`.
- `STORAGE_BACKEND=fs|s3` ; entrées pipeline attendues sous la racine du storage
  (`cpro/exports`, `cpro/factures_unzipped`, `oda/...`, `budat/...`).
- `ALBERT_API_KEY` / `ALBERT_BASE_URL` pour le LLM.
- `API_ENABLED` (défaut `false`) : `true` monte les routes `/api/` et OAuth2
  (`/oauth/`, `/.well-known/oauth-*`) ; sinon 404. Le process MCP, qui proxy
  vers `/api/`, doit être arrêté séparément quand l'API est désactivée.
- `PROD_DB_URL` : accès optionnel à la base de production pour investiguer
  bugs et choix de conception. Lecture seule : ne jamais écrire en prod, et
  toujours borner les requêtes SQL (`LIMIT`) vu le volume de données.
