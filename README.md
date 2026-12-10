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

## Run a backtest

With candle history loaded for the selected market, send a request to the worker.
Use UTC timestamps and choose an exclusive end time. The example uses the
OKX BTC/USDT history verified in the project work log.

```powershell
$backtest = @{
  exchange = 'okx'
  symbol = 'BTC/USDT'
  timeframe = '1m'
  from = '2026-12-08T20:29:00Z'
  to = '2026-12-10T20:28:00Z'
  strategy = @{ id = 'ema-cross'; fast = 12; slow = 26 }
  initialCash = 10000
  positionFraction = 1
  fees = @{ takerFee = 0.001; slippage = 0.0005 }
} | ConvertTo-Json
$run = Invoke-RestMethod -Method Post -Uri http://localhost:3001/api/backtest `
  -ContentType 'application/json' -Body $backtest
Invoke-RestMethod -Uri "http://localhost:3001/api/backtest/$($run.runId)"
```

The worker runs the simulation synchronously and returns the parameters, closed
trades, final equity, return, maximum drawdown, buy-and-hold return, and trade
metrics. It saves the result in MySQL before returning a `runId` and
`createdAt`. The GET request returns the saved result by ID after a worker
restart. An unknown run ID returns HTTP 404. Timestamps use Unix milliseconds. Expectancy
uses the quote currency. Sharpe is calculated per candle with a zero risk-free
rate, and undefined metrics are returned as `null`.

The endpoint accepts up to 20,000 candles per request. Unknown markets return
HTTP 404. Incomplete history or insufficient candles for the EMA warm-up
returns HTTP 422. Fee and slippage inputs are fractions, so `0.001` represents
0.1% per fill.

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
