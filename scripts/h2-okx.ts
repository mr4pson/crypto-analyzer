import { writeFileSync } from 'node:fs';
import {
  equalWeightPortfolio, H1_INITIAL_CASH, H2_SETTINGS, h2Schedule, measureDailyEquity,
  pairedBlockBootstrap, randomizeH2, runH1Portfolio,
} from '@crypto-analyzer/backtest';
import type { H1Rebalance } from '@crypto-analyzer/backtest';
import { loadOkxPortfolioData } from './okx-portfolio-data';

const START = Date.parse('2023-09-25');
const END = Date.parse('2023-12-25');
const RANDOM_RUNS = 200;
const [tapePath, noticesPath, output] = process.argv.slice(2);
if (!output) throw new Error('Usage: h2-okx.ts TAPE NOTICES OUTPUT');

const { days, trading, notices, baskets, audit } = loadOkxPortfolioData(tapePath, noticesPath, START, END);
if (audit.issues.length || baskets.length !== 13 || baskets.some(({ basket }) => basket.length !== 15)) {
  throw new Error(`H2 requires thirteen audited top-15 baskets: ${JSON.stringify(audit.issues)}`);
}

const schedules = H2_SETTINGS.map((settings) => h2Schedule(days, baskets, settings));
const weeklyEqual = equalWeightPortfolio(baskets);
const initialEqual = weeklyEqual.slice(0, 1);
const randomSchedules = Array.from({ length: RANDOM_RUNS }, (_, index) => randomizeH2(schedules[0], index + 1));

function evaluate(cost: 1 | 2) {
  function simulate(schedule: readonly H1Rebalance[]) {
    const ledger = runH1Portfolio(trading, schedule, notices, cost);
    const metrics = measureDailyEquity(ledger.equity, H1_INITIAL_CASH);
    const winners = ledger.closedPnl.filter((pnl) => pnl > 0).sort((a, b) => b - a);
    const grossProfit = winners.reduce((sum, pnl) => sum + pnl, 0);
    const tail = winners.slice(0, Math.ceil(ledger.closedPnl.length * 0.05)).reduce((sum, pnl) => sum + pnl, 0);
    return { ...ledger, ...metrics, closedPositions: ledger.closedPnl.length, rebalances: schedule.length,
      topProfitShare: grossProfit > 0 ? tail / grossProfit : null,
      returnWithoutTopProfit: metrics.totalReturn - tail / H1_INITIAL_CASH };
  }

  const variants = schedules.map((schedule, index) => ({ settings: H2_SETTINGS[index], ...simulate(schedule) }));
  const [primary] = variants;
  const random = randomSchedules.map((schedule, index) => ({ seed: index + 1, ...simulate(schedule) }))
    .sort((a, b) => a.totalReturn - b.totalReturn || a.seed - b.seed);
  const controls = {
    weeklyEqual: simulate(weeklyEqual), initialEqual: simulate(initialEqual), cash: simulate([]),
    randomMedian: random[RANDOM_RUNS / 2 - 1],
  };
  const intervals = Object.fromEntries(Object.entries(controls).map(([name, control]) =>
    [name, pairedBlockBootstrap(primary.returns.map(({ openTime, value }, index) =>
      ({ openTime, strategy: value, benchmark: control.returns[index].value })),
    { block: 'month', seed: 20261211 })]));
  const p95 = random[Math.ceil(RANDOM_RUNS * 0.95) - 1].totalReturn;
  const checks = {
    positiveReturn: primary.totalReturn > 0,
    positiveVsCash: intervals.cash.difference.lower > 0,
    positiveVsWeeklyEqual: intervals.weeklyEqual.difference.lower > 0,
    beatsRandom: primary.totalReturn > p95,
    enoughActivity: primary.closedPositions >= 100 || primary.rebalances >= 36,
    stableNeighbors: variants.slice(1).every(({ totalReturn }) => totalReturn > 0),
    riskAdjusted: [controls.weeklyEqual, controls.initialEqual].every((control) =>
      primary.sharpe !== null && control.sharpe !== null && (primary.sharpe >= control.sharpe ||
        (primary.sharpe >= control.sharpe - 0.1 && primary.maxDrawdown <= control.maxDrawdown * 2 / 3))),
  };
  const randomRuns = random.map(({ seed, totalReturn, closedPositions, fills, turnover }) =>
    ({ seed, totalReturn, closedPositions, fills, turnover }));
  return { cost, variants, controls, intervals, randomRuns, p95, checks };
}

const normal = evaluate(1);
const stress = evaluate(2);
const go = Object.values(stress.checks).every(Boolean);
writeFileSync(output, JSON.stringify({ audit, normal, stress, go }, null, 2) + '\n');
console.log(JSON.stringify({ days: audit.days, baskets: baskets.length, go,
  normal: { h2: normal.variants[0].totalReturn, weeklyEqual: normal.controls.weeklyEqual.totalReturn },
  stress: { h2: stress.variants[0].totalReturn, weeklyEqual: stress.controls.weeklyEqual.totalReturn } }));
