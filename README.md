# crypto-analyzer

Research and (later) trading-bot platform for crypto on minute/hour horizons.
Nx monorepo: NestJS (`apps/api`, `apps/worker`), Angular with SCSS and Lucide icons (`apps/web`), shared libs in `libs/`.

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

Host-run and containerized apps use `DATABASE_URL` and `REDIS_URL` for their connections.

## Collect new candles

Set `MARKET_DATA_SUBSCRIPTIONS=BTC/USDT@1m,ETH/USDT@5m` in `.env` and
restart the worker to collect those markets on the configured `EXCHANGE`.
The worker polls public market data every 15 seconds and saves closed candles
to MySQL. It resumes each subscription from the last stored candle after
a restart. Leave the setting empty to keep collection disabled.

The worker publishes collected candles to the Redis stream
`crypto-analyzer:candle.closed` after saving them. To inspect recent activity
when using Compose:

```powershell
docker compose exec redis redis-cli XREVRANGE crypto-analyzer:candle.closed + - COUNT 5
```

## Record paper signals

Open **Paper** at `/paper` in the web app to review portfolios, recent executions,
rejections, manual pause status, and the current risk profile. Use **Refresh** to
load the latest data.
**Portfolio history** charts the latest 240 saved equity and drawdown values
for the selected currency. The valuation slider shows the figures at a
specific point in time. History starts with the first candle valuation saved
by this version.

Set `PAPER_SIGNALS_ENABLED=true` and `TRADING_MODE=paper` in `.env`, then restart
the worker. On first enablement the worker reads retained closed-candle events.
New events come from `MARKET_DATA_SUBSCRIPTIONS`. EMA 12/26 needs at least 27
consecutive closed candles on the event's timeframe, including that event's
candle. Use backfill to load earlier candles if needed. Both upward and downward
crossings are recorded as signals without creating orders or positions.

```powershell
Invoke-RestMethod 'http://localhost:3000/api/paper/signals?limit=20'
```

To also simulate fills, set `PAPER_EXECUTION_ENABLED=true` and restart the worker.
The worker processes retained outbox candles and then follows new ones. Each
signal is eligible only on the immediately following candle of the same market
and timeframe. The worker uses that candle's open once the candle has closed.
The model keeps one virtual long per market and timeframe. Risk limits apply
across exchanges and timeframes and use 1,000 units of reference capital per
quote currency. Position sizing includes a 0.1% taker fee and 0.05% adverse
slippage on each side. Entry cost also stays within the available paper cash.

When the net realized loss reaches the active profile's daily threshold for a
quote currency, the worker rejects new entries with `daily_loss_limit` until
the next UTC day. EMA exits and stops still execute. The worker assigns PnL to
the UTC date of the execution candle's opening timestamp.

A missing candle expires an EMA signal. A stop remains active on the next
available candle. An open below the stop uses the candle's open and can exceed
the modeled loss. Otherwise a low that touches the stop uses the stop price
before slippage, including on the entry candle. Fills use the candle's opening
timestamp and are recorded after it closes. New entries use `BASE/QUOTE` pairs.

```powershell
Invoke-RestMethod 'http://localhost:3000/api/paper/fills?limit=20'
Invoke-RestMethod 'http://localhost:3000/api/paper/rejections?limit=20'
```

The worker values each open position at its latest processed closed candle.
The portfolio summary combines cash, open market value, and realized and
unrealized PnL for each quote currency. Entry fees reduce the value of an open
position. Exit fees are included when an exit is filled. The portfolio peak
starts at the greater of the reference capital and the first saved valuation.
On upgrade the worker initializes missing portfolios from saved fills and
candles. Subsequent valuations retain that peak across restarts.

`PAPER_MAX_DRAWDOWN_PCT` sets the conservative profile's per-currency limit and defaults to 5%.
The worker rejects new entries with `drawdown_limit` when the last saved
valuation reaches the limit. Exits and stops continue, and entries can resume
when a later valuation falls below the limit. The portfolio endpoint reports
both the configured limit and whether the saved valuation has reached it.

```powershell
Invoke-RestMethod 'http://localhost:3000/api/paper/portfolios?limit=20'
Invoke-RestMethod 'http://localhost:3000/api/paper/portfolios/USDT/history?limit=240'
```

### Pause new paper entries

Set `PAPER_CONTROL_TOKEN` in `.env` and restart the API. Generate a token with
`node -p "require('node:crypto').randomBytes(32).toString('base64url')"`.
The pause is global across paper currencies and persists in MySQL. The worker
records `manual_pause` for new entries it processes while paused and keeps
executing stops and exits. Resuming applies to future entry decisions.

```powershell
$control = 'http://localhost:3000/api/paper/control'
$paperToken = node --env-file=.env -p 'process.env.PAPER_CONTROL_TOKEN'
$headers = @{ Authorization = "Bearer $paperToken" }
Invoke-RestMethod $control
Invoke-RestMethod $control -Method Put -Headers $headers -ContentType 'application/json' -Body '{"paused":true,"reason":"Review positions"}'
Invoke-RestMethod "$control/history?limit=20" -Headers $headers
Invoke-RestMethod $control -Method Put -Headers $headers -ContentType 'application/json' -Body '{"paused":false}'
```

### Switch the paper bot's risk profile

Use the profile switcher on `/paper` with `PAPER_CONTROL_TOKEN`. Both profiles
simulate long-only spot trades at 1×. The limits apply to new entries. Open
positions keep their stops, and any existing daily halt or manual pause remains
in effect.

| Limit | Conservative | Aggressive |
| --- | ---: | ---: |
| Modeled risk per trade | 0.5% | 1.5% |
| Stop distance | 2% | 2.5% |
| Open exposure per quote currency | 60% | 90% |
| Open positions per quote currency | 3 | 5 |
| Daily realized loss halt | 2% | 5% |
| Drawdown entry halt | 5% by default | 15% |

`TRADING_RISK_PROFILE` sets the startup choice until the first successful switch
to a different profile. MySQL stores that choice and the audit history. Set the
same startup profile and conservative drawdown limit for both API and worker.
Profile status is public. Switching and reading audit notes require the token.

```powershell
Invoke-RestMethod "$control/profile"
Invoke-RestMethod "$control/profile" -Method Put -Headers $headers -ContentType 'application/json' -Body '{"profile":"aggressive","reason":"Compare paper profiles"}'
Invoke-RestMethod "$control/profile/history?limit=20" -Headers $headers
```

## Run a backtest

Open **Backtests** in the web app to browse saved runs, check their statuses
and open a run's parameters, metrics and trades.

New backtests use the paper bot's spot execution rules (`spot-v1`). These
include position sizing from stop risk, cash and exposure limits, stop fills,
the UTC daily loss halt and the drawdown limit. The run saves the effective
profile and rule version. Select a profile explicitly or use the current paper
profile as of submission. The default 1,000 quote units, 0.1% taker fee and
0.05% slippage match the paper bot.

The backtest form offers two independent strategy options. The regime filter
allows new EMA long entries only when the signal candle closes above its
50-candle SMA on the selected timeframe. The ATR option sets a fixed initial
stop at the entry fill price minus 2 × Wilder ATR(14). ATR uses the latest 57
closed candles, including the signal candle. A wider stop reduces position size
under the same risk budget. EMA exits and protective stops stay active.

The **Mean reversion (Bollinger Bands)** strategy is available in Backtests
and through `strategy: { id: 'mean-reversion' }` in `POST /api/backtest`.
It buys after a bounce back above the lower band (SMA 20 minus two population
standard deviations) while the close is still below SMA 20. A fresh cross up
through SMA 20 exits the trade. Both signals use closed candles and execute
on the next candle under `spot-v1` with the chosen profile's fixed stop.
The optional sideways filter (`strategy.sidewaysFilter: true`) allows an
entry when absolute price change is at most 3% and directional efficiency
is at most 0.08 over the last 168 completed price changes on the run's
timeframe, ending at the signal candle. Use 169 warm-up candles to make
the filter available from the first trading candle. Existing exit rules apply.
To override the defaults through the API, supply
`sidewaysFilter: { lookbackBars: 168, maxDrift: 0.03, maxEfficiency: 0.08 }`.
For comparisons, use at least one more warm-up candle than the longest
lookback in the comparison. See the [comparison by market regime](docs/REGIME_COMPARISON.md).

For paper, set `PAPER_MARKET_REGIME_FILTER=true` and/or `PAPER_ATR_STOP=true`
in `.env`, then restart the worker. Both flags default to false. The worker
saves the stop distance with each new ATR signal and keeps the stop of an
existing position.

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
  riskProfile = 'conservative'
  initialCash = 1000
  positionFraction = 1
  fees = @{ takerFee = 0.001; slippage = 0.0005 }
} | ConvertTo-Json
$run = Invoke-RestMethod -Method Post -Uri http://localhost:3001/api/backtest `
  -ContentType 'application/json' -Body $backtest
$runUri = "http://localhost:3001/api/backtest/$($run.runId)"
for ($i = 0; $i -lt 30 -and $run.status -in @('queued', 'running'); $i++) {
  Start-Sleep -Seconds 1
  $run = Invoke-RestMethod -Uri $runUri
}
$run
```

POST returns HTTP 202 with `runId`, `createdAt` and `status: queued` after
saving the request in MySQL. The worker processes it through BullMQ using
`REDIS_URL`. GET returns `queued`, `running`, `completed` or `failed`.
A completed run includes the original parameters, trades and metrics. A failed
run includes an error message. Saved results remain available after a restart.

The endpoint accepts up to 20,000 candles per run. Unknown markets and run IDs
return HTTP 404. Incomplete history or insufficient candles for the EMA warm-up
makes an accepted run fail. Timestamps use Unix milliseconds. Expectancy uses
the quote currency, Sharpe is calculated per candle with a zero risk-free rate,
and undefined metrics are returned as `null`. Fee and slippage inputs are
fractions, so `0.001` represents 0.1% per fill.

To compare the options in isolation, use **Warm-up candles** set to 57 or
submit the same request three times with `warmupCandles = 57`. Change only `strategy.marketRegimeFilter` or
`strategy.atrStop`. Run the baseline with both options omitted. Warm-up candles
are available to indicators, and the first fill can occur on the following candle.

For a direct comparison with paper, replay the same ordered candle series and
EMA warm-up from an empty portfolio, with one market and timeframe, the same
balance, profile and fees, and the paper pause off. The bot can also share its
cash and limits among several markets in one quote currency. A backtest
models one market at a time and marks an open position at the final close.

Set `aggregateFrom = '1m'` in the PowerShell request to build the chosen
timeframe from stored minute candles. For example, use `timeframe = '5m'`,
`from = '2026-12-08T20:30:00Z'`, and `to = '2026-12-10T20:25:00Z'`
with the sample data above. Align both timestamps to the target timeframe
in UTC. A missing minute causes the run to fail with an incomplete history error.
The run details show which candle source was used.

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
