import { seededRandom } from './research-random';

export interface PairedReturn {
  /** UTC timestamp of the trading period. Returns are fractions. */
  openTime: number;
  strategy: number;
  benchmark: number;
}

interface Interval {
  mean: number;
  lower: number;
  upper: number;
}

/** Resample whole calendar blocks jointly and report percentile intervals for arithmetic mean returns. */
export function pairedBlockBootstrap(
  returns: readonly PairedReturn[],
  { block, seed, repeats = 10_000, confidence = 0.90 }:
    { block: 'week' | 'month'; seed: number; repeats?: number; confidence?: number },
): { blocks: number; strategy: Interval; benchmark: Interval; difference: Interval } {
  if (!Number.isSafeInteger(repeats) || repeats < 2 || !(confidence > 0 && confidence < 1)) {
    throw new RangeError('bootstrap requires at least two repeats and confidence between zero and one');
  }
  const groups = new Map<number, { count: number; strategy: number; benchmark: number }>();
  let last = -Infinity;
  let strategicTotal = 0;
  let benchmarkTotal = 0;
  for (const row of returns) {
    if (!Number.isFinite(row.openTime) || row.openTime <= last || !Number.isFinite(row.strategy) || !Number.isFinite(row.benchmark)) {
      throw new RangeError('paired returns require strictly increasing timestamps and finite values');
    }
    last = row.openTime;
    const group = calendarBlock(row.openTime, block);
    const totals = groups.get(group) ?? { count: 0, strategy: 0, benchmark: 0 };
    totals.count++;
    totals.strategy += row.strategy;
    totals.benchmark += row.benchmark;
    strategicTotal += row.strategy;
    benchmarkTotal += row.benchmark;
    groups.set(group, totals);
  }
  const blocks = [...groups.values()];
  if (blocks.length < 2) throw new RangeError('bootstrap requires at least two calendar blocks');
  const random = seededRandom(seed);
  const strategy: number[] = [];
  const benchmark: number[] = [];
  const difference: number[] = [];
  for (let repeat = 0; repeat < repeats; repeat++) {
    let count = 0;
    let a = 0;
    let b = 0;
    for (let index = 0; index < blocks.length; index++) {
      const sample = blocks[Math.floor(random() * blocks.length)];
      count += sample.count;
      a += sample.strategy;
      b += sample.benchmark;
    }
    strategy.push(a / count);
    benchmark.push(b / count);
    difference.push((a - b) / count);
  }
  const bounds = (sample: number[], mean: number): Interval => {
    sample.sort((a, b) => a - b);
    return { mean, lower: quantile(sample, (1 - confidence) / 2), upper: quantile(sample, (1 + confidence) / 2) };
  };
  return {
    blocks: blocks.length,
    strategy: bounds(strategy, strategicTotal / returns.length),
    benchmark: bounds(benchmark, benchmarkTotal / returns.length),
    difference: bounds(difference, (strategicTotal - benchmarkTotal) / returns.length),
  };
}

function calendarBlock(openTime: number, block: 'week' | 'month'): number {
  // The Unix epoch was a Thursday. Add three days to align weeks to UTC Monday.
  if (block === 'week') return Math.floor((Math.floor(openTime / 86_400_000) + 3) / 7);
  const utc = new Date(openTime);
  return utc.getUTCFullYear() * 12 + utc.getUTCMonth();
}

function quantile(sorted: readonly number[], probability: number): number {
  const index = (sorted.length - 1) * probability;
  const floor = Math.floor(index);
  return sorted[floor] + (sorted[Math.ceil(index)] - sorted[floor]) * (index - floor);
}
