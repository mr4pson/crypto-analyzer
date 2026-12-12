import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import {
  equalH5Weights, H1_INITIAL_CASH, H5_MARKETS, H5_SETTINGS, h5Schedule, measureDailyEquity,
  pairedBlockBootstrap, randomizeH5, runH1Portfolio, UTC_DAY_MS,
} from '@crypto-analyzer/backtest';
import type { H1Bar, H1Day, H1Rebalance } from '@crypto-analyzer/backtest';

const WARMUP = Date.parse('2016-11-01');
const START = Date.parse('2017-01-01');
const END = Date.parse('2021-07-01');
const RANDOM_RUNS = 200;
const [tapePath, output] = process.argv.slice(2);
if (!output) throw new Error('Usage: h5-coinbase.ts CANDLE_TAPE OUTPUT');

type Candle = [time: number, low: number, high: number, open: number, close: number, volume: number];
type Tape = Record<string, { requests: { url: string; sha256: string; returned: number }[]; candles: Candle[] }>;

const snapshot = readFileSync(tapePath);
const source: Tape = JSON.parse(snapshot.toString('utf8'));
const expected = (END - WARMUP) / UTC_DAY_MS;
for (const market of H5_MARKETS) {
  const rows = source[market]?.candles;
  const requests = source[market]?.requests;
  if (!rows || !requests?.length || requests.some(({ url, sha256 }) =>
    !url.startsWith(`https://api.exchange.coinbase.com/products/${market}/candles?`) || !/^[a-f0-9]{64}$/.test(sha256))) {
    throw new Error(`Missing candle provenance for ${market}`);
  }
  const available = new Set(rows.map(([time]) => time * 1_000));
  const missing = Array.from({ length: expected }, (_, index) => WARMUP + index * UTC_DAY_MS)
    .filter((ts) => !available.has(ts));
  if (rows.length !== expected || missing.length) {
    throw new Error(`Incomplete ${market} series: ${JSON.stringify(missing.map((ts) => new Date(ts).toISOString()))}`);
  }
  for (const [index, row] of rows.entries()) {
    const [time, low, high, open, close, volume] = row;
    if (row.length !== 6 || !row.every(Number.isFinite) || time * 1_000 !== WARMUP + index * UTC_DAY_MS ||
        !(low > 0 && low <= Math.min(open, close) && Math.max(open, close) <= high && volume > 0)) {
      throw new Error(`Invalid candle for ${market} at ${time}`);
    }
  }
}

const days: H1Day[] = Array.from({ length: expected }, (_, index) => {
  const openTime = WARMUP + index * UTC_DAY_MS;
  const markets = Object.fromEntries(H5_MARKETS.map((market) => {
    const [, , , open, close] = source[market].candles[index];
    // The USD replay uses only candle prices. This feed does not expose intraday execution timestamps.
    const bar: H1Bar = [openTime, open, openTime, close, 0];
    return [market, bar];
  }));
  return { openTime, markets };
});
const trading = days.filter(({ openTime }) => openTime >= START);
const schedules = H5_SETTINGS.map((settings) => h5Schedule(days, START, settings));
if (schedules[0].length !== 54) throw new Error('Expected 54 H5 monthly rebalances');
const dates = schedules[0].map(({ openTime }) => openTime);
const fixed100 = dates.map((time) => equalH5Weights(time, 1));
const fixed60 = dates.map((time) => equalH5Weights(time, 0.6));
const random = Array.from({ length: RANDOM_RUNS }, (_, index) => randomizeH5(schedules[0], index + 1));

function run(cost: 1 | 2) {
  function simulate(schedule: readonly H1Rebalance[]) {
    const ledger = runH1Portfolio(trading, schedule, [], cost);
    const metrics = measureDailyEquity(ledger.equity, H1_INITIAL_CASH);
    const gains = ledger.closedPnl.length ? ledger.closedPnl :
      ledger.equity.map(({ equity }, index) => equity - (ledger.equity[index - 1]?.equity ?? H1_INITIAL_CASH));
    const winners = gains.filter((gain) => gain > 0).sort((a, b) => b - a);
    const sum = winners.reduce((total, gain) => total + gain, 0);
    const topCount = Math.ceil((ledger.closedPnl.length || winners.length) * 0.05);
    const top = winners.slice(0, topCount).reduce((total, gain) => total + gain, 0);
    return {
      ...ledger, ...metrics, closedPositions: ledger.closedPnl.length, rebalances: schedule.length,
      tail: { basis: ledger.closedPnl.length ? 'closed positions' : 'positive days',
        topCount, positiveCount: winners.length, profitShare: sum ? top / sum : null,
        returnWithoutTop: metrics.totalReturn - top / H1_INITIAL_CASH },
    };
  }

  const variants = schedules.map((schedule, index) => ({
    settings: H5_SETTINGS[index],
    meanTargetExposure: schedule.reduce((sum, { weights }) =>
      sum + [...weights.values()].reduce((gross, weight) => gross + weight, 0), 0) / schedule.length,
    ...simulate(schedule),
  }));
  const [primary] = variants;
  const simulations = random.map((schedule, index) => ({ seed: index + 1, ...simulate(schedule) }))
    .sort((a, b) => a.totalReturn - b.totalReturn || a.seed - b.seed);
  const controls = { cash: simulate([]), buyHold: simulate(fixed100.slice(0, 1)),
    fixed100: simulate(fixed100), fixed60: simulate(fixed60), randomMedian: simulations[RANDOM_RUNS / 2 - 1] };
  const intervals = Object.fromEntries(Object.entries(controls).map(([name, control]) =>
    [name, pairedBlockBootstrap(primary.returns.map(({ openTime, value }, i) =>
      ({ openTime, strategy: value, benchmark: control.returns[i].value })),
    { block: 'month', seed: 20261211 })]));
  const p95 = simulations[Math.ceil(0.95 * RANDOM_RUNS) - 1].totalReturn;
  const checks = {
    positiveReturn: primary.totalReturn > 0,
    positiveVsCash: intervals.cash.difference.lower > 0,
    positiveVsFixed60: intervals.fixed60.difference.lower > 0,
    reducedDrawdown: primary.maxDrawdown <= controls.fixed100.maxDrawdown * 2 / 3,
    riskAdjusted: [controls.buyHold, controls.fixed100, controls.fixed60].every((control) =>
      primary.sharpe !== null && control.sharpe !== null && (primary.sharpe >= control.sharpe ||
        (primary.sharpe >= control.sharpe - 0.1 && primary.maxDrawdown <= control.maxDrawdown * 2 / 3))),
    beatsRandom: primary.totalReturn > p95,
    enoughActivity: primary.rebalances >= 36 || primary.closedPositions >= 100,
    stableNeighbors: variants.slice(1).every(({ totalReturn }) => totalReturn > 0),
  };
  return { variants, controls, intervals, p95, checks,
    randomRuns: simulations.map(({ seed, totalReturn, fills, turnover }) => ({ seed, totalReturn, fills, turnover })) };
}

const normal = run(1);
const stress = run(2);
const go = Object.values(stress.checks).every(Boolean);
const audit = {
  inputSha256: createHash('sha256').update(snapshot).digest('hex'),
  requests: Object.fromEntries(H5_MARKETS.map((market) => [market, source[market].requests])),
  warmupDays: expected - trading.length, evaluatedDays: trading.length, rebalances: dates.length,
};
const exposure = schedules[0].map(({ openTime, weights }) => ({
  openTime, gross: [...weights.values()].reduce((sum, weight) => sum + weight, 0),
}));
writeFileSync(output, JSON.stringify({ audit, exposure, normal, stress, go }, null, 2) + '\n');
console.log(JSON.stringify({ audit: { ...audit, requests: undefined }, go, stress: stress.checks,
  normalReturn: normal.variants[0].totalReturn, stressReturn: stress.variants[0].totalReturn }));
