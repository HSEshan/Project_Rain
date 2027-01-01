---
paths:
  - "docker-compose*.yml"
  - "Caddyfile*"
  - "**/Dockerfile*"
  - "nginx.conf.example"
  - "generate_env_files.py"
  - "check_config.py"
  - "backup.sh"
  - "restore.sh"
  - "livekit*.yaml"
---

# Compose, edge and production shape

- **Production is one small server** (1 vCPU, 2 GB, no swap) behind the host's Nginx, shared with another project. Caddy listens on `127.0.0.1:8081`.
- `Caddyfile.dev.example` goes with `docker-compose.yml` (`:8080`, frontend from Vite). `Caddyfile.example` goes with `docker-compose-prod.yml` (`:8081`, frontend
  from nginx, TLS at the host). They are not interchangeable. The live `Caddyfile` is a copy: update it with `cat`, then recreate `edge`.
- **Images are built by CI, never on the server.** They are public: nothing private may be in a build context. `worker` is
  rest_api's image with another command, so release both together.
- **A flag is written in one place, the Dockerfile's CMD.** Compose sets no `command:` for our services, except `worker`. A flag once sat in a
  Dockerfile without ever running, because compose overrode it.
- The Python services run as uid 10001. `rest_api` checks at startup that it can write to `MEDIA_ROOT`.
- `generate_env_files.py` writes matching env files; `check_config.py` compares every setting two of them must agree on, without printing values. Run it
  after any edit by hand. New Postgres passwords need a new `postgres_data` volume.

## Traps

- **A database dump holds every account and message.** `.gitignore` covers where they are written. Never put one anywhere else.
- **Every health check starts a process.** They share `x-health`: every 3 s while starting, then once a minute. At every 10 s they were a fifth of the
  CPU in use.
- Health checks cannot use `curl`; the image has none. Use Python's `urllib.request`.
- `depends_on` needs `condition: service_healthy` for Postgres and Redis, or a cold start loses the race.
- **rest_api's 640 MB limit is set by the largest image it accepts** (520 MB measured). Raising `MAX_PIXELS` means measuring again.
- **Caddy needs 0.12 MB per person online.** Its memory limit is a limit on people.
- `postgres:16-trixie` names its Debian release on purpose. Another one sorts text differently and quietly breaks indexes.
