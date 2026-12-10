# crypto-analyzer

Research and (later) trading-bot platform for crypto on minute/hour horizons.
Nx monorepo: NestJS (`apps/api`, `apps/worker`), Angular + PrimeNG (`apps/web`), shared libs in `libs/`.

Docs for developers and agents: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/WORKLOG.md](docs/WORKLOG.md).

> Not financial advice. Default mode is **paper**; live trading is disabled by default.

## Requirements

- Node.js 24+ (Nest 12 is ESM-only), Yarn 1.x
- Either Docker, or locally installed MySQL 8 and Redis

## Quick start

```bash
yarn install
cp .env.example .env        # PowerShell: Copy-Item .env.example .env
```

### Option A: with Docker

```bash
yarn infra:up               # MySQL + Redis in containers, apps run on the host
yarn dev                    # api (3000), worker (3001), web (4200)
# or run everything in containers:
yarn docker:up              # web on http://localhost:8080
```

### Option B: without Docker

1. Install MySQL 8 and Redis (on Windows: Redis via WSL or Memurai).
2. Create the database and user matching `DATABASE_URL` in `.env`:

   ```sql
   CREATE DATABASE crypto_analyzer CHARACTER SET utf8mb4;
   CREATE USER 'crypto'@'%' IDENTIFIED BY 'crypto';
   GRANT ALL ON crypto_analyzer.* TO 'crypto'@'%';
   ```

3. `yarn dev`

The apps only read `DATABASE_URL` / `REDIS_URL`, so both options behave identically.

## Commands

| Command                                | What it does                                       |
| -------------------------------------- | -------------------------------------------------- |
| `yarn dev`                             | serve api, worker and web together                 |
| `yarn nx serve api` / `worker` / `web` | serve one app                                      |
| `yarn test`                            | all unit tests                                     |
| `yarn lint`                            | lint all projects (includes module boundary rules) |
| `yarn build`                           | build everything                                   |
| `yarn infra:up` / `infra:down`         | MySQL + Redis in Docker                            |
| `yarn docker:up` / `docker:down`       | full stack in Docker                               |
