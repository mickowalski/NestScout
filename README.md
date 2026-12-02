# NestScout

NestScout is a command-line application for exploring historical apartment listings. Docker and the Docker Compose plugin are the only required application tools on the host.

## Setup with PostgreSQL in Compose

Copy `.env.example` to `.env`, set `DB_PASSWORD`, the model settings and `OPENAI_API_KEY`. The repository contains the fixed Kaggle sales CSVs in `data/archive/`. The directory is mounted read-only at `/app/data/archive`. The required CSV filenames and import procedure will be specified with the catalogue importer.

```sh
cp .env.example .env
docker compose run --build --rm app
```

To check the database connection independently of the model and CSVs, run `docker compose run --build --rm app --check-db`. Run `docker compose run --build --rm app --check-model` to check access to the configured OpenAI model. The latter requires network access and valid provider credentials. Only the OpenAI provider is currently implemented. PostgreSQL stores data in the named `postgres_data` volume. `docker compose down` stops and removes containers while preserving the volume. Changing the database credentials in `.env` does not update a previously initialized PostgreSQL volume.

## Existing PostgreSQL

Copy `.env.example` to `.env.local` and set `DB_HOST=host.docker.internal`, `DB_PORT`, `DB_NAME`, `DB_USER`, and `DB_PASSWORD` for the existing database. Set `DB_SSLMODE` when required. Configure PostgreSQL to listen on an address reachable from the container, allow the connection in `pg_hba.conf`, and grant the role access to the database and permission to create objects in the target schema. On Linux the Compose configuration maps `host.docker.internal` to the host gateway. Docker Desktop provides access to the host through the same hostname.

```sh
docker compose --env-file .env.local -f compose.local.yml run --build --rm app
```

Append `--check-db` to check the connection. The app-only configuration does not start PostgreSQL.

## Local development

Python 3.11+ and uv are required to run the application directly on the host. Copy and complete `.env` as described above, then start PostgreSQL in Compose and install the locked dependencies.

```sh
docker compose up -d --wait db
uv sync --locked
DB_HOST=127.0.0.1 uv run --env-file .env nestscout --check-db
DB_HOST=127.0.0.1 uv run --env-file .env nestscout
```

PostgreSQL is exposed only on the host loopback interface. The default host port is 5432. If it is occupied, set `DB_HOST_PORT` in `.env`, restart the database service, and also set `DB_PORT` to that value for host CLI commands, for example `DB_HOST=127.0.0.1 DB_PORT=5433 uv run --env-file .env nestscout --check-db`. Compose uses port 5432 inside its network. The host can check model access with `uv run --env-file .env nestscout --check-model`.

Catalogue import and conversational sessions are planned in development plan points 2 and 4. Until implemented, a normal CLI launch reports that catalogue initialization is unavailable. The connection check requires no model credentials or CSV files.
