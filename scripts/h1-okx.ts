import { writeFileSync } from 'node:fs';
import {
  H1_INITIAL_CASH, H1_SETTINGS, h1Schedule, measureDailyEquity, pairedBlockBootstrap,
  randomizeH1, runH1Portfolio,
} from '@crypto-analyzer/backtest';
import type { H1Basket, H1Day, H1Delisting, H1Rebalance } from '@crypto-analyzer/backtest';

import { loadOkxPortfolioData } from './okx-portfolio-data';

const TEST_START = Date.parse('2024-01-01');
const TEST_END = Date.parse('2026-12-01');
const RANDOM_RUNS = 200;

function hold({ openTime }: H1Basket, markets: readonly string[]): H1Rebalance[] {
  return [{ openTime, basket: markets, weights: new Map(markets.map((symbol) => [symbol, 1 / markets.length])) }];
}

function runCosts(
  tape: readonly H1Day[], trading: readonly H1Day[], baskets: readonly H1Basket[], notices: readonly H1Delisting[],
  cost: 1 | 2, final: boolean,
) {
  const schedules = H1_SETTINGS.map((settings) => h1Schedule(tape, baskets, settings));
  const run = (schedule: readonly H1Rebalance[]) => runH1Portfolio(trading, schedule, notices, cost);
  const variants = schedules.map((schedule, index) => {
    const ledger = run(schedule);
    const { returns, ...metrics } = measureDailyEquity(ledger.equity, H1_INITIAL_CASH);
    const profits = ledger.closedPnl.filter((pnl) => pnl > 0).sort((a, b) => b - a);
    const top = profits.slice(0, Math.ceil(ledger.closedPnl.length * 0.05)).reduce((sum, pnl) => sum + pnl, 0);
    const totalProfit = profits.reduce((sum, pnl) => sum + pnl, 0);
    return { settings: H1_SETTINGS[index], ...ledger, ...metrics, returns,
      closedPositions: ledger.closedPnl.length, rebalances: schedule.length,
      topFivePercentProfitShare: totalProfit ? top / totalProfit : null };
  });
  const evaluate = (schedule: readonly H1Rebalance[]) => {
    const ledger = run(schedule);
    const { returns, ...metrics } = measureDailyEquity(ledger.equity, H1_INITIAL_CASH);
    return { equity: ledger.equity, ...metrics };
  };
  const btc = evaluate(hold(baskets[0], ['BTC-USDT']));
  const basket = evaluate(hold(baskets[0], baskets[0].basket));
  const cash = evaluate([]);
  const randomReturns = Array.from({ length: RANDOM_RUNS }, (_, seed) =>
    measureDailyEquity(run(randomizeH1(schedules[0], seed + 1)).equity, H1_INITIAL_CASH).totalReturn)
    .sort((a, b) => a - b);
  const p95 = randomReturns[Math.ceil(RANDOM_RUNS * 0.95) - 1];
  const primary = variants[0];
  const interval = final ? pairedBlockBootstrap(primary.returns.map(({ openTime, value }) =>
    ({ openTime, strategy: value, benchmark: 0 })), { block: 'month', seed: 20261211 }) : null;
  const checks = {
    positiveReturn: primary.totalReturn > 0,
    positiveInterval: interval !== null && interval.difference.lower > 0,
    enoughActivity: primary.closedPositions >= 100 || primary.rebalances >= 36,
    beatsRandom: primary.totalReturn > p95,
    riskAdjusted: [btc, basket].every((control) => primary.sharpe !== null && control.sharpe !== null &&
      (primary.sharpe >= control.sharpe ||
        (primary.sharpe >= control.sharpe - 0.1 && primary.maxDrawdown <= control.maxDrawdown * 2 / 3))),
    stableNeighbors: variants.slice(1).every(({ totalReturn }) => totalReturn > 0),
  };
  return { cost, variants, controls: { btc, basket, cash }, randomReturns, p95, interval, checks };
}

const [mode, tapePath, noticesPath, fromText, endText, output] = process.argv.slice(2);
if (!['audit', 'development', 'final'].includes(mode) || !output) {
  throw new Error('Usage: h1-okx.ts audit|development|final TAPE NOTICES START END OUTPUT');
}
const from = Date.parse(fromText);
const end = Date.parse(endText);
if (!/^\d{4}-\d{2}-\d{2}$/.test(fromText) || !/^\d{4}-\d{2}-\d{2}$/.test(endText) || !(from < end)) {
  throw new Error('Expected increasing ISO date boundaries in UTC');
}
if ((mode === 'development' && end > TEST_START) || (mode === 'final' && (from !== TEST_START || end !== TEST_END))) {
  throw new Error('Dates violate the preregistered development or holdout boundary');
}
const { days, trading, notices, baskets, audit } = loadOkxPortfolioData(tapePath, noticesPath, from, end);
const { issues, archives } = audit;

if (mode === 'audit') {
  writeFileSync(output, JSON.stringify(audit, null, 2) + '\n');
  console.log(JSON.stringify({ days: audit.days, archives: Object.keys(archives).length, weeks: baskets.length, issues }));
} else {
  if (issues.length || !baskets[0]?.basket.length || baskets[0]?.openTime !== from) {
    throw new Error(`Cannot evaluate H1 with unresolved issues or without a start-day basket: ${JSON.stringify(issues)}`);
  }
  const normal = runCosts(days, trading, baskets, notices, 1, mode === 'final');
  const stress = runCosts(days, trading, baskets, notices, 2, mode === 'final');
  const go = mode === 'final' ? Object.values(stress.checks).every(Boolean) : null;
  writeFileSync(output, JSON.stringify({ audit, normal, stress, go }, null, 2) + '\n');
  console.log(JSON.stringify({ weeks: baskets.length, normal: normal.variants[0].totalReturn,
    stress: stress.variants[0].totalReturn, go }));
}
