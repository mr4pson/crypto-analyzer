import { runResearchBacktest } from './research-api.mjs';

// Fixed experiment design. The last test ends before the earlier BTC/USDT sample.
const API = (process.argv[2] ?? 'http://localhost:3001/api').replace(/\/$/, '');
const MARKETS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT'];
const VARIANTS = [
  { id: 'ema', flags: {} },
  { id: 'sma50', flags: { marketRegimeFilter: true } },
  { id: 'atr', flags: { atrStop: true } },
];
const HOUR = 3_600_000;
const DAY = HOUR * 24;
const TRAIN_DAYS = 28;
const TEST_DAYS = 14;
const FIRST_TEST = Date.UTC(2026, 8, 14);
const FOLDS = 4;
const WARMUP = 57;
const COSTS = {
  standard: { takerFee: 0.001, slippage: 0.0005 },
  stress: { takerFee: 0.002, slippage: 0.001 },
};
const iso = (timestamp) => new Date(timestamp).toISOString();

async function run(symbol, from, to, variant, costs) {
  const historyFrom = from - WARMUP * HOUR;
  const settings = {
    exchange: 'okx',
    symbol,
    timeframe: '1h',
    from: iso(historyFrom),
    to: iso(to),
    warmupCandles: WARMUP,
    strategy: { id: 'ema-cross', fast: 12, slow: 26, ...variant.flags },
    riskProfile: 'conservative',
    initialCash: 1000,
    positionFraction: 1,
    fees: { makerFee: 0, ...costs },
  };
  return runResearchBacktest(API, settings);
}

function selectVariant(training) {
  // A tolerance keeps equal returns from being ranked by decimal noise.
  const equal = (a, b) => Math.abs(a - b) <= 1e-8;
  return VARIANTS.reduce((best, next) => {
    const a = training[next.id];
    const b = training[best.id];
    if (!equal(a.returnPct, b.returnPct)) return a.returnPct > b.returnPct ? next : best;
    if (!equal(a.drawdownPct, b.drawdownPct)) return a.drawdownPct < b.drawdownPct ? next : best;
    return best;
  }).id;
}

async function studyMarket(symbol) {
  const folds = [];
  for (let index = 0; index < FOLDS; index++) {
    const testFrom = FIRST_TEST + index * TEST_DAYS * DAY;
    const testTo = testFrom + TEST_DAYS * DAY;
    const trainFrom = testFrom - TRAIN_DAYS * DAY;
    const training = Object.fromEntries(await Promise.all(VARIANTS.map(async (variant) => [
      variant.id, await run(symbol, trainFrom, testFrom, variant, COSTS.standard),
    ])));
    const selected = selectVariant(training);

    const test = Object.fromEntries(await Promise.all(Object.entries(COSTS).map(async ([kind, costs]) => [
      kind,
      Object.fromEntries(await Promise.all(VARIANTS.map(async (variant) => [
        variant.id, await run(symbol, testFrom, testTo, variant, costs),
      ]))),
    ])));
    folds.push({ symbol, trainFrom: iso(trainFrom), testFrom: iso(testFrom), testTo: iso(testTo), selected, training, test });
    console.error(`${symbol} ${iso(testFrom).slice(0, 10)}: ${selected}`);
  }
  return folds;
}

function summarize(folds) {
  return Object.fromEntries(Object.keys(COSTS).map((cost) => [
    cost,
    Object.fromEntries([...VARIANTS.map(({ id }) => id), 'selected'].map((id) => {
      const rows = folds.map((fold) => fold.test[cost][id === 'selected' ? fold.selected : id]);
      return [id, {
        observations: rows.length,
        meanReturnPct: rows.reduce((sum, row) => sum + row.returnPct, 0) / rows.length,
        worstDrawdownPct: Math.max(...rows.map((row) => row.drawdownPct)),
        profitable: rows.filter((row) => row.returnPct > 0).length,
        trades: rows.reduce((sum, row) => sum + row.trades, 0),
        stops: rows.reduce((sum, row) => sum + row.stops, 0),
      }];
    })),
  ]));
}

try {
  const folds = (await Promise.all(MARKETS.map(studyMarket))).flat();
  console.log(JSON.stringify({
    summary: summarize(folds),
    byMarket: Object.fromEntries(MARKETS.map((symbol) => [symbol, summarize(folds.filter((fold) => fold.symbol === symbol))])),
    folds,
  }));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
