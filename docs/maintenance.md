# Mise à jour de l'app en production

## 1. Mettre à jour les paquets

Carence de 7 jours : aucune release publiée il y a moins de 7 jours n'est
installée. `--exclude-newer` bloque les uploads postérieurs à la date donnée
(UTC), calculée au moment du run.

```sh
CUTOFF=$(date -u -d '7 days ago' +%Y-%m-%dT%H:%M:%SZ)
uv lock --upgrade --exclude-newer "$CUTOFF"   # met à jour uv.lock (workspace entier)
uv sync --all-packages                         # resynchronise l'environnement local
```

### Security fixes

La carence ne s'applique jamais aux security fixes : si `uv audit` (base
OSV/GHSA) remonte une vulnérabilité avec une version fixed disponible, le fix
est appliqué dans tous les cas, quel que soit son âge.

```sh
uv audit --output-format json
# pour chaque finding ayant des fixed_versions non vides :
uv lock --upgrade-package <paquet>   # lève la carence pour ce paquet seul
uv sync --all-packages
uv audit                              # le finding doit avoir disparu
```

Ne monter que le paquet concerné (`--upgrade-package`), jamais de
`uv lock --upgrade` sans `--exclude-newer` ; le paquet + l'ID de la CVE sont
cités dans le commit. Si aucune version fixed n'existe, la vulnérabilité reste
ouverte : la documenter dans le commit.

Vérifications avant de pousser :

```sh
uv run ruff format --check
uv run ruff check
uv run ty check
uv run pytest --no-migrations tests
```

## 2. Push sur main (GitHub)

```sh
git checkout main
git pull
# commits...
git push origin main
```

## 3. Push sur Scalingo

### 3.1 Configurer le remote `scalingo` (une seule fois)

Prérequis : CLI Scalingo installé, `scalingo login` fait, et votre clé SSH
enregistrée sur votre compte Scalingo.

Avec le CLI (le remote est nommé `scalingo`) :

```sh
scalingo git-setup
```

Ou manuellement, avec l'URL SSH du dépôt indiquée dans le dashboard Scalingo
(section « Dépôt Git ») :

```sh
git remote add scalingo git@ssh.osc-secnum-fr1.scalingo.com:gestion-eclairee-prod.git
```

Vérifier :

```sh
git remote -v   # doit lister origin (GitHub) et scalingo (Scalingo)
```

### 3.2 Déployer

```sh
git push scalingo main
```

Le build se lance automatiquement (buildpacks Python). Le `postdeploy` du
`Procfile` exécute `python manage.py migrate` (désactivable avec
`DISABLE_MIGRATE=1`).

Surveiller :

```sh
scalingo --app gestion-eclairee-prod logs
```

## Ordre conseillé

paquets → vérifs → `origin main` → `scalingo main`, pour ne déployer que ce
qui est déjà sur GitHub.

## Mises à jour PostgreSQL

Les mises à jour de la base PostgreSQL (montées de version planifiées par
Scalingo) se gèrent depuis le dashboard Scalingo de l'app, dans la section de
l'add-on PostgreSQL — pas depuis le dépôt ni en ligne de commande. Prévenir
l'équipe avant de lancer une mise à jour majeure (fenêtre de maintenance,
vérifications post-upgrade).
