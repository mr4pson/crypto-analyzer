import { requestJson, runResearchBacktest } from './research-api.mjs';

const WORKER_API = (process.argv[2] ?? 'http://localhost:3001/api').replace(/\/$/, '');
const CANDLES_API = (process.argv[3] ?? 'http://localhost:3000/api').replace(/\/$/, '');
const MARKETS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT'];
const STRATEGIES = {
  ema: { id: 'ema-cross', fast: 12, slow: 26, marketRegimeFilter: true },
  meanReversion: { id: 'mean-reversion' },
};
const COSTS = {
  standard: { makerFee: 0, takerFee: 0.001, slippage: 0.0005 },
  stress: { makerFee: 0, takerFee: 0.002, slippage: 0.001 },
};
const HOUR = 3_600_000;
const WARMUP = 57;
const HOURS_PER_WINDOW = 168;
const WINDOW_COUNT = 12;
const FIRST_WINDOW = Date.UTC(2026, 4, 18);
const END_WINDOW = FIRST_WINDOW + WINDOW_COUNT * HOURS_PER_WINDOW * HOUR;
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

async function classifyMarket(symbol) {
  const start = FIRST_WINDOW - HOUR;
  const query = new URLSearchParams({ exchange: 'okx', symbol, timeframe: '1h', from: start, to: END_WINDOW });
  const { candles } = await requestJson(`${CANDLES_API}/candles?${query}`);
  if (candles.length !== WINDOW_COUNT * HOURS_PER_WINDOW + 1
    || candles.some((candle, index) => candle.openTime !== start + index * HOUR
      || !Number.isFinite(candle.close) || candle.close <= 0)) {
    throw new Error(`Missing or invalid hourly candles for ${symbol}`);
  }
  return Array.from({ length: WINDOW_COUNT }, (_, index) => {
    const offset = index * HOURS_PER_WINDOW;
    const from = FIRST_WINDOW + offset * HOUR;
    const to = from + HOURS_PER_WINDOW * HOUR;
    const closes = candles.slice(offset, offset + HOURS_PER_WINDOW + 1).map((candle) => candle.close);
    return { symbol, from, to, ...classify(closes) };
  });
}

async function compareMarket(windows) {
  const results = [];
  for (const window of windows) {
    const { symbol, from, to } = window;
    const settings = {
      exchange: 'okx', symbol, timeframe: '1h', from: iso(from - WARMUP * HOUR), to: iso(to),
      warmupCandles: WARMUP, riskProfile: 'conservative', initialCash: 1000, positionFraction: 1,
    };
    const resultsByCost = await Promise.all(Object.entries(COSTS).map(async ([cost, fees]) => [
      cost,
      Object.fromEntries(await Promise.all(Object.entries(STRATEGIES).map(async ([id, strategy]) => [
        id, await runResearchBacktest(WORKER_API, { ...settings, strategy, fees }),
      ]))),
    ]));
    results.push({ ...window, from: iso(from), to: iso(to), results: Object.fromEntries(resultsByCost) });
    console.error(`${window.symbol} ${iso(from).slice(0, 10)} ${window.regime}`);
  }
  return results;
}

function summarize(windows) {
  return Object.fromEntries(Object.keys(COSTS).map((cost) => [
    cost,
    Object.fromEntries(Object.keys(STRATEGIES).map((id) => {
      const rows = windows.map((window) => window.results[cost][id]);
      return [id, {
        meanReturnPct: rows.length ? rows.reduce((total, row) => total + row.returnPct, 0) / rows.length : null,
        worstDrawdownPct: rows.length ? Math.max(...rows.map((row) => row.drawdownPct)) : null,
        trades: rows.reduce((total, row) => total + row.trades, 0),
        stops: rows.reduce((total, row) => total + row.stops, 0),
        profitable: rows.filter((row) => row.returnPct > 0).length,
      }];
    })),
  ]));
}

try {
  const classified = (await Promise.all(MARKETS.map(classifyMarket))).flat();
  const included = classified.filter(({ regime }) => regime !== 'mixed');
  if (!included.some(({ regime }) => regime === 'sideways') || !included.some(({ regime }) => regime !== 'sideways')) {
    throw new Error('The predefined sample must include trending and sideways windows');
  }
  const windows = (await Promise.all(MARKETS.map((symbol) =>
    compareMarket(included.filter((window) => window.symbol === symbol))))).flat();
  const groups = {
    trending: windows.filter(({ regime }) => regime === 'up' || regime === 'down'),
    up: windows.filter(({ regime }) => regime === 'up'),
    down: windows.filter(({ regime }) => regime === 'down'),
    sideways: windows.filter(({ regime }) => regime === 'sideways'),
  };
  const summary = Object.fromEntries(Object.entries(groups).map(([key, rows]) => [
    key, { observations: rows.length, ...summarize(rows) },
  ]));
  console.log(JSON.stringify({
    summary,
    windows,
    excluded: classified.filter(({ regime }) => regime === 'mixed')
      .map((window) => ({ ...window, from: iso(window.from), to: iso(window.to) })),
  }));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
