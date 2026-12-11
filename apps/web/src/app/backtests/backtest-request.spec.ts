import {
  DEFAULT_FORM,
  MAX_BACKTEST_CANDLES,
  backtestPeriod,
  sourceTimeframe,
  toBackfillBody,
  toBacktestBody,
  validateForm,
  type BacktestFormValue,
} from './backtest-request';

const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const now = Date.UTC(2026, 11, 11, 3, 25, 40);
const form = (patch: Partial<BacktestFormValue> = {}): BacktestFormValue => ({ ...DEFAULT_FORM, ...patch });

describe('backtestPeriod', () => {
  it('ends at the last completed candle boundary and spans whole candles', () => {
    expect(backtestPeriod(form({ timeframe: '1h', days: 2 }), now)).toEqual({
      to: Date.UTC(2026, 11, 11, 3),
      from: Date.UTC(2026, 11, 9, 3),
    });
  });

  it('aligns both ends to the timeframe', () => {
    const { from, to } = backtestPeriod(form({ timeframe: '4h', days: 10 }), now);
    expect(from % (4 * HOUR)).toBe(0);
    expect(to % (4 * HOUR)).toBe(0);
  });
});

describe('toBacktestBody', () => {
  it('omits EMA inputs from a mean-reversion request', () => {
    const input = form({ strategy: 'mean-reversion', fast: 0, slow: 0, marketRegimeFilter: true, atrStop: true });
    expect(validateForm(input, now)).toEqual([]);
    expect(toBacktestBody(input, now).strategy).toEqual({ id: 'mean-reversion' });
  });

  it('sends the sideways filter only for mean reversion', () => {
    expect(toBacktestBody(form({ strategy: 'mean-reversion', sidewaysFilter: true }), now).strategy)
      .toEqual({ id: 'mean-reversion', sidewaysFilter: true });
    expect(toBacktestBody(form({ sidewaysFilter: true }), now).strategy)
      .toEqual({ id: 'ema-cross', fast: 12, slow: 26 });
  });

  it('converts percentages to fractions and dates to ISO UTC', () => {
    const body = toBacktestBody(form({ days: 1, takerFeePct: 0.1, slippagePct: 0.05 }), now);
    expect(body).toEqual({
      symbol: 'BTC/USDT',
      timeframe: '1h',
      from: '2026-12-10T03:00:00.000Z',
      to: '2026-12-11T03:00:00.000Z',
      strategy: { id: 'ema-cross', fast: 12, slow: 26 },
      initialCash: 1000,
      positionFraction: 1,
      fees: { makerFee: 0, takerFee: 0.001, slippage: 0.0005 },
    });
  });

  it('asks the worker to aggregate 1m candles when requested', () => {
    expect(toBacktestBody(form({ aggregate: true }), now).aggregateFrom).toBe('1m');
    expect(toBacktestBody(form(), now)).not.toHaveProperty('aggregateFrom');
  });

  it('sends the same warm-up with only the selected strategy option', () => {
    const regime = toBacktestBody(form({ warmupCandles: 57, marketRegimeFilter: true }), now);
    const atr = toBacktestBody(form({ warmupCandles: 57, atrStop: true }), now);
    expect(regime.warmupCandles).toBe(57);
    expect(atr.warmupCandles).toBe(57);
    expect(regime.strategy).toEqual({ id: 'ema-cross', fast: 12, slow: 26, marketRegimeFilter: true });
    expect(atr.strategy).toEqual({ id: 'ema-cross', fast: 12, slow: 26, atrStop: true });
  });
});

describe('history to download', () => {
  it('needs the target timeframe, or 1m when aggregating', () => {
    expect(sourceTimeframe(form({ timeframe: '15m' }))).toBe('15m');
    expect(sourceTimeframe(form({ timeframe: '15m', aggregate: true }))).toBe('1m');
    expect(toBackfillBody(form({ timeframe: '15m', aggregate: true, days: 7 }))).toEqual({
      symbol: 'BTC/USDT',
      timeframe: '1m',
      days: 8, // one extra day: a backtest starts at a candle boundary before "now - days"
    });
  });
});

describe('validateForm', () => {
  it('accepts the defaults', () => {
    expect(validateForm(form(), now)).toEqual([]);
  });

  it.each<[string, Partial<BacktestFormValue>, RegExp]>([
    ['empty symbol', { symbol: ' ' }, /symbol/i],
    ['fast not below slow', { fast: 26, slow: 26 }, /fast EMA/i],
    ['fractional period', { fast: 1.5 }, /whole numbers/i],
    ['zero balance', { initialCash: 0 }, /balance/i],
    ['fee of 100%', { takerFeePct: 100 }, /between 0% and 100%/i],
    ['aggregating into 1m', { timeframe: '1m', aggregate: true }, /larger than 1m/i],
    ['more than 20000 candles', { timeframe: '1m', days: 30 }, /at most 20,000/i],
    ['warm-up that consumes the run', { timeframe: '1h', days: 1, warmupCandles: 24 }, /warm-up/i],
  ])('rejects %s', (_name, patch, message) => {
    expect(validateForm(form(patch), now).join(' ')).toMatch(message);
  });

  it('allows exactly the maximum number of candles', () => {
    // 20000 one-minute candles = 13.888... days; 13 days = 18720 candles
    expect(validateForm(form({ timeframe: '1m', days: 13 }), now)).toEqual([]);
    expect(MAX_BACKTEST_CANDLES).toBe(20_000);
    expect(DAY).toBe(86_400_000);
  });
});
