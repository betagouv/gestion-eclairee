# Trois bases de données : applicative (`default`), pipeline (`data`) et SFTP (`sftp`)

Statut : accepté

Les données sont réparties sur trois bases Postgres. Django est configuré avec
trois alias dans `DATABASES` :

- `default` (`DATABASE_URL`) : base applicative — `User`, `OAuthApplication`,
  `RateLimitCount`, sessions, admin, `SftpIngestState` (état de suivi de
  l'ingestion SFTP). C'est la seule base migrée (`manage.py migrate` ne touche
  qu'elle).
- `data` (`DATA_DATABASE_URL`) : base du pipeline — toutes les tables
  bronze/silver/gold, extraction PDF, classification GM, créées en SQL brut par
  le pipeline. **Repli sur `DATABASE_URL` si la variable est absente** (dev/test :
  les alias pointent alors vers la même base).
- `sftp` (`SFTP_DATABASE_URL`) : base dédiée aux tables `sftp_*` créées en SQL
  brut par `ingest_sftp` (bucket S3 alimenté par SFTP, ingestion nocturne).
  **Repli sur `DATABASE_URL` si la variable est absente** (dev/test).

## Décisions

- **Routeur dédié** : `gesec.routers.DataRouter` (`DATABASE_ROUTERS`). Les
  modèles de données non gérés (`gesec.MetaBudat`) sont lus/écrits sur `data` ;
  tout le reste reste sur `default` (`db_for_read`/`db_for_write` renvoient
  `None`). `allow_migrate` renvoie `False` pour `data` et `sftp` : aucune
  migration ne s'y applique, les tables y sont créées en SQL brut (pipeline,
  ingest_sftp).
- **Un seul point d'accès par base** : `gesec/data/db.py`
  (`get_data_database_url` / `get_sftp_database_url`, lus dans
  `settings.DATABASES`, et `get_connection` pour psycopg — aucune lecture de
  variable d'environnement dans le code). Tous les sous-modules de `gesec.data`
  y passent : `pipeline/db.py` (`create_engine`, donc `execute_sql`,
  `iter_rows_from_table`, `load_rows_from_table`, `TableWriter`) et
  `classify_gm/gold.py` visent `data`. `create_engine` accepte une URL
  optionnelle et met en cache un moteur par URL ; seul `sftp_ingest.py` passe
  `get_sftp_database_url()`. Aucun changement dans les ~25 autres modules du
  pipeline : sans argument, `create_engine()` cible toujours `data`.
- **L'API lit les données sur `data` via l'ORM** : `/api/meta-budat/`
  (`MetaBudat`) est routé vers `data` ; le MCP ne change pas (passe-plat HTTP).
- **`SftpIngestState` reste sur `default`** : c'est de l'état applicatif
  (etag/date de modification par fichier), pas une donnée SFTP ; le garder sur
  `default` évite de rerouter un modèle géré (migration 0012) et casse moins le
  dev/test où les alias sont confondus.
- **Repli direct de `sftp` sur `DATABASE_URL`** (pas de cascade via
  `DATA_DATABASE_URL`) : la base SFTP est indépendante du pipeline ETL.
- **Tests** : `DATA_DATABASE_URL`/`SFTP_DATABASE_URL` non définis → `data` et
  `sftp` = miroirs de `default` (même base de test, Django déduplique la
  création). Les tests data déclarent `databases="__all__"` (ou la liste des
  alias concernés) pour que chaque alias soit configuré (son `NAME` est alors
  réécrit vers la base de test, même en run ciblé) ; les tests ORM sur
  `MetaBudat` créent la table via `connections["data"]`, les tests SFTP lisent
  les tables `sftp_*` via `create_engine(get_sftp_database_url())`.

## Options écartées

- Un seul alias avec un schéma séparé (`search_path`) : écarté — la séparation
  demandée est physique (base distincte), pas logique.
- Router par `app_label` : écarté — `User`/`OAuthApplication` et `MetaBudat`
  partagent l'app `gesec` ; le routage se fait par modèle (`DATA_MODELS`).
- Rendre `DATA_DATABASE_URL`/`SFTP_DATABASE_URL` obligatoires partout : écarté —
  casse le setup local existant sans bénéfice ; le repli sur `DATABASE_URL`
  garde dev/test simples, la séparation n'étant effective que là où la
  variable est définie.
- Cascade `SFTP_DATABASE_URL` → `DATA_DATABASE_URL` → `DATABASE_URL` : écartée,
  la base SFTP n'a aucun lien avec le pipeline.
- Déplacer `SftpIngestState` sur `sftp` : écarté — modèle géré, il faudrait une
  migration qui le retire de `default` et une règle `allow_migrate` dédiée,
  sans bénéfice (faible volume, état applicatif).

## Conséquences

- En production, définir `DATA_DATABASE_URL` et `SFTP_DATABASE_URL` (bases
  dédiées) ; sans les variables, le pipeline et l'ingest SFTP écriraient dans
  la base applicative comme avant.
- Les tables `sftp_*` existantes dans la base `data` sont migrées à la main,
  hors code : `pg_dump --table='sftp_*' <base data> | psql <base sftp>`, puis
  suppression des tables de la base `data`.
- Metabase (consommateur des tables `sftp_*`, préfixe `metabase/`) doit être
  repointé sur la base `sftp`.
- `scripts/synthese_budat.py` reste paramétré par variable d'env nommée
  (`PROD_DB_URL`, etc.) : pointer dessus la base `data`.
- Les sauvegardes/restauration et droits Postgres doivent couvrir les trois
  bases séparément.
