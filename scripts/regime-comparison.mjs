import { requestJson, runResearchBacktest } from './research-api.mjs';

const WORKER_API = (process.argv[2] ?? 'http://localhost:3001/api').replace(/\/$/, '');
const CANDLES_API = (process.argv[3] ?? 'http://localhost:3000/api').replace(/\/$/, '');
const MARKETS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT'];
const STRATEGIES = {
  ema: { id: 'ema-cross', fast: 12, slow: 26, marketRegimeFilter: true },
  meanReversion: { id: 'mean-reversion' },
};
const SIDEWAYS_STRATEGIES = { ...STRATEGIES, meanReversionSideways: { id: 'mean-reversion', sidewaysFilter: true } };
const REFERENCE_FILTER = { lookbackBars: 168, maxDrift: 0.03, maxEfficiency: 0.08 };
const SENSITIVITY_STRATEGIES = {
  ...STRATEGIES,
  ...Object.fromEntries(Object.entries({
    reference: {},
    window84: { lookbackBars: 84 },
    window336: { lookbackBars: 336 },
    drift015: { maxDrift: 0.015 },
    drift060: { maxDrift: 0.06 },
    efficiency004: { maxEfficiency: 0.04 },
    efficiency016: { maxEfficiency: 0.16 },
  }).map(([id, change]) => [
    id, { id: 'mean-reversion', sidewaysFilter: { ...REFERENCE_FILTER, ...change } },
  ])),
};
const COSTS = {
  standard: { makerFee: 0, takerFee: 0.001, slippage: 0.0005 },
  stress: { makerFee: 0, takerFee: 0.002, slippage: 0.001 },
};
const HOUR = 3_600_000;
const WARMUP = 57;
const HOURS_PER_WINDOW = 168;
const SAMPLES = new Map([
  ['original', { from: Date.UTC(2026, 4, 18), weeks: 12, regimes: ['up', 'down', 'sideways'] }],
  ['independent-trends', { from: Date.UTC(2025, 6, 7), weeks: 44, regimes: ['up', 'down'] }],
  ['causal-sideways', {
    from: Date.UTC(2025, 0, 6), weeks: 26, regimes: ['up', 'down', 'sideways', 'mixed'],
    strategies: SIDEWAYS_STRATEGIES, warmup: 169,
  }],
  ['sideways-sensitivity', {
    from: Date.UTC(2024, 6, 1), weeks: 26, regimes: ['up', 'down', 'sideways', 'mixed'],
    strategies: SENSITIVITY_STRATEGIES, warmup: 337,
  }],
]);
const iso = (ms) => new Date(ms).toISOString();

function classify(closes) {
  let path = 0;
  for (let index = 1; index < closes.length; index++) {
    path += Math.abs(Math.log(closes[index] / closes[index - 1]));
  }
  const ratio = closes[closes.length - 1] / closes[0];
  const netReturn = ratio - 1;
  const efficiency = path > 0 ? Math.abs(Math.log(ratio)) / path : 0;
  let regime = 'mixed';
  if (Math.abs(netReturn) >= 0.06 && efficiency >= 0.12) regime = netReturn > 0 ? 'up' : 'down';
  if (Math.abs(netReturn) <= 0.03 && efficiency <= 0.08) regime = 'sideways';
  return { regime, netReturnPct: netReturn * 100, efficiency };
}

async function classifyMarket(symbol, sample) {
  const start = sample.from - HOUR;
  const end = sample.from + sample.weeks * HOURS_PER_WINDOW * HOUR;
  const query = new URLSearchParams({ exchange: 'okx', symbol, timeframe: '1h', from: start, to: end });
  const { candles } = await requestJson(`${CANDLES_API}/candles?${query}`);
  if (candles.length !== sample.weeks * HOURS_PER_WINDOW + 1
    || candles.some((candle, index) => candle.openTime !== start + index * HOUR
      || !Number.isFinite(candle.close) || candle.close <= 0)) {
    throw new Error(`Missing or invalid hourly candles for ${symbol}`);
  }
  return Array.from({ length: sample.weeks }, (_, index) => {
    const offset = index * HOURS_PER_WINDOW;
    const from = sample.from + offset * HOUR;
    const to = from + HOURS_PER_WINDOW * HOUR;
    const closes = candles.slice(offset, offset + HOURS_PER_WINDOW + 1).map((candle) => candle.close);
    return { symbol, from, to, ...classify(closes) };
  });
}

async function compareMarket(windows, strategies, warmup) {
  const results = [];
  for (const window of windows) {
    const { symbol, from, to } = window;
    const settings = {
      exchange: 'okx', symbol, timeframe: '1h', from: iso(from - warmup * HOUR), to: iso(to),
      warmupCandles: warmup, riskProfile: 'conservative', initialCash: 1000, positionFraction: 1,
    };
    const resultsByCost = await Promise.all(Object.entries(COSTS).map(async ([cost, fees]) => [
      cost,
      Object.fromEntries(await Promise.all(Object.entries(strategies).map(async ([id, strategy]) => [
        id, await runResearchBacktest(WORKER_API, { ...settings, strategy, fees }),
      ]))),
    ]));
    results.push({ ...window, from: iso(from), to: iso(to), results: Object.fromEntries(resultsByCost) });
    console.error(`${window.symbol} ${iso(from).slice(0, 10)} ${window.regime}`);
  }
  return results;
}

function summarize(windows, strategies) {
  // Results from correlated markets in one week share that week's weight.
  const weeks = Map.groupBy(windows, (window) => window.from);
  const average = (values) => values.length ? values.reduce((total, value) => total + value, 0) / values.length : null;
  return Object.fromEntries(Object.keys(COSTS).map((cost) => [
    cost,
    Object.fromEntries(Object.keys(strategies).map((id) => {
      const rows = windows.map((window) => window.results[cost][id]);
      return [id, {
        meanReturnPct: average(rows.map((row) => row.returnPct)),
        meanReturnByWeekPct: average([...weeks.values()].map((week) =>
          average(week.map((window) => window.results[cost][id].returnPct)))),
        worstDrawdownPct: rows.length ? Math.max(...rows.map((row) => row.drawdownPct)) : null,
        trades: rows.reduce((total, row) => total + row.trades, 0),
        stops: rows.reduce((total, row) => total + row.stops, 0),
        profitable: rows.filter((row) => row.returnPct > 0).length,
      }];
    })),
  ]));
}

try {
  const name = process.argv[4] ?? 'original';
  const sample = SAMPLES.get(name);
  if (!sample) throw new Error(`Unknown sample: ${name}. Choose ${[...SAMPLES.keys()].join(', ')}.`);
  const strategies = sample.strategies ?? STRATEGIES;
  const classified = (await Promise.all(MARKETS.map((symbol) => classifyMarket(symbol, sample)))).flat();
  const included = classified.filter(({ regime }) => sample.regimes.includes(regime));
  for (const regime of sample.regimes) {
    const dates = new Set(included.filter((window) => window.regime === regime).map(({ from }) => from));
    const minimum = name === 'independent-trends' ? 2 : 1;
    if (dates.size < minimum) throw new Error(`Sample ${name} needs at least ${minimum} distinct ${regime} weeks`);
  }
  const windows = (await Promise.all(MARKETS.map((symbol) =>
    compareMarket(included.filter((window) => window.symbol === symbol), strategies, sample.warmup ?? WARMUP)))).flat();
  const groups = {
    all: windows,
    trending: windows.filter(({ regime }) => regime === 'up' || regime === 'down'),
    up: windows.filter(({ regime }) => regime === 'up'),
    down: windows.filter(({ regime }) => regime === 'down'),
    sideways: windows.filter(({ regime }) => regime === 'sideways'),
    mixed: windows.filter(({ regime }) => regime === 'mixed'),
  };
  const summary = Object.fromEntries(Object.entries(groups).map(([key, rows]) => [
    key, { observations: rows.length, calendarWeeks: new Set(rows.map((window) => window.from)).size, ...summarize(rows, strategies) },
  ]));
  console.log(JSON.stringify({
    sample: name,
    summary,
    windows,
    excluded: classified.filter(({ regime }) => !sample.regimes.includes(regime))
      .map((window) => ({ ...window, from: iso(window.from), to: iso(window.to) })),
  }));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
