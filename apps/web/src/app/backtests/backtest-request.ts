import { PAPER_REFERENCE_CAPITAL, PAPER_SPOT_FEES, TIMEFRAMES, timeframeToMs, type RiskProfileId, type Timeframe } from '@crypto-analyzer/core';

/** Same ceiling as the worker; a longer period would be rejected there. */
export const MAX_BACKTEST_CANDLES = 20_000;
const DAY = 86_400_000;

export interface BacktestFormValue {
  strategy: 'ema-cross' | 'mean-reversion';
  symbol: string;
  timeframe: Timeframe;
  days: number;
  /** Build candles of `timeframe` from stored 1m candles. */
  aggregate: boolean;
  fast: number;
  slow: number;
  /** Percent, e.g. 0.1 means 0.1%. */
  takerFeePct: number;
  slippagePct: number;
  initialCash: number;
  riskProfile: RiskProfileId | '';
  marketRegimeFilter: boolean;
  sidewaysFilter: boolean;
  atrStop: boolean;
  warmupCandles: number;
}

export const DEFAULT_FORM: BacktestFormValue = {
  strategy: 'ema-cross',
  symbol: 'BTC/USDT',
  timeframe: '1h',
  days: 30,
  aggregate: false,
  fast: 12,
  slow: 26,
  takerFeePct: PAPER_SPOT_FEES.takerFee * 100,
  slippagePct: PAPER_SPOT_FEES.slippage * 100,
  initialCash: PAPER_REFERENCE_CAPITAL,
  riskProfile: '',
  marketRegimeFilter: false,
  sidewaysFilter: false,
  atrStop: false,
  warmupCandles: 0,
};

export const TIMEFRAME_OPTIONS: readonly Timeframe[] = TIMEFRAMES;

/** The candle timeframe that must be in the database for this form. */
export function sourceTimeframe(form: BacktestFormValue): Timeframe {
  return form.aggregate && form.timeframe !== '1m' ? '1m' : form.timeframe;
}

/** `[from, to)` ending at the last completed candle boundary before `now`, in UTC ms. */
export function backtestPeriod(form: BacktestFormValue, now: number): { from: number; to: number } {
  const step = timeframeToMs(form.timeframe);
  const to = Math.floor(now / step) * step;
  const from = Math.max(0, Math.floor((to - form.days * DAY) / step) * step);
  return { from, to };
}

export function validateForm(form: BacktestFormValue, now = Date.now()): string[] {
  const errors: string[] = [];
  if (form.symbol.trim().length < 3) errors.push('Enter a market symbol, for example BTC/USDT.');
  if (!(form.days > 0)) errors.push('The period must be at least one day.');
  if (form.strategy === 'ema-cross') {
    if (!Number.isInteger(form.fast) || form.fast < 1 || !Number.isInteger(form.slow) || form.slow < 1) {
      errors.push('EMA periods must be whole numbers of at least 1.');
    } else if (form.fast >= form.slow) {
      errors.push('The fast EMA period must be smaller than the slow one.');
    }
  }
  if (!(form.initialCash > 0)) errors.push('The initial balance must be positive.');
  if (!(form.takerFeePct >= 0 && form.takerFeePct < 100) || !(form.slippagePct >= 0 && form.slippagePct < 100)) {
    errors.push('Fee and slippage must be between 0% and 100%.');
  }
  if (form.aggregate && form.timeframe === '1m') errors.push('Aggregation needs a timeframe larger than 1m.');
  const { from, to } = backtestPeriod(form, now);
  const candles = (to - from) / timeframeToMs(form.timeframe);
  if (!Number.isInteger(form.warmupCandles) || form.warmupCandles < 0 || form.warmupCandles >= candles) {
    errors.push('Warm-up must be a whole number of candles shorter than the selected period.');
  }
  if (candles > MAX_BACKTEST_CANDLES) {
    errors.push(`This period is ${Math.round(candles).toLocaleString('en-US')} candles; at most ${MAX_BACKTEST_CANDLES.toLocaleString('en-US')} are allowed. Shorten the period or use a larger timeframe.`);
  }
  return errors;
}

/** Body of `POST /api/backtest` (worker). Percentages become fractions. */
export function toBacktestBody(form: BacktestFormValue, now = Date.now()) {
  const { from, to } = backtestPeriod(form, now);
  return {
    symbol: form.symbol.trim(),
    timeframe: form.timeframe,
    ...(form.aggregate ? { aggregateFrom: '1m' as const } : {}),
    ...(form.riskProfile ? { riskProfile: form.riskProfile } : {}),
    ...(form.warmupCandles > 0 ? { warmupCandles: form.warmupCandles } : {}),
    from: new Date(from).toISOString(),
    to: new Date(to).toISOString(),
    strategy: form.strategy === 'mean-reversion' ? {
      id: 'mean-reversion' as const,
      ...(form.sidewaysFilter ? { sidewaysFilter: true } : {}),
    } : {
      id: 'ema-cross' as const, fast: form.fast, slow: form.slow,
      ...(form.marketRegimeFilter ? { marketRegimeFilter: true } : {}),
      ...(form.atrStop ? { atrStop: true } : {}),
    },
    initialCash: form.initialCash,
    positionFraction: 1,
    fees: { makerFee: 0, takerFee: form.takerFeePct / 100, slippage: form.slippagePct / 100 },
  };
}

/**
 * Body of `POST /api/backfill` (worker): enough history for this form. The worker counts days back from the
 * current moment, while a backtest starts at a candle boundary, so one extra day guarantees the first candle.
 */
export function toBackfillBody(form: BacktestFormValue) {
  return { symbol: form.symbol.trim(), timeframe: sourceTimeframe(form), days: form.days + 1 };
}
