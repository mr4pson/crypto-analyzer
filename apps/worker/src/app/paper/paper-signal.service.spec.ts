import type { Candle, CandleClosedEvent } from '@crypto-analyzer/core';
import type {
  CandleRepository,
  PaperSignalRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import { PaperSignalService } from './paper-signal.service';

const minute = 60_000;

function candle(index: number, close: number): Candle {
  return { openTime: index * minute, open: close, high: close, low: close, close, volume: 1 };
}

const event: CandleClosedEvent = {
  exchange: 'okx',
  symbol: 'BTC/USDT',
  timeframe: '1m',
  candle: candle(30, 20),
};

function setup(history: Candle[], alreadyEvaluated = false) {
  const symbols = { findId: vi.fn().mockResolvedValue(7) };
  const candles = { range: vi.fn().mockResolvedValue(history) };
  const signals = { hasEvaluated: vi.fn().mockResolvedValue(alreadyEvaluated), save: vi.fn() };
  const service = new PaperSignalService(
    symbols as unknown as SymbolRepository,
    candles as unknown as CandleRepository,
    signals as unknown as PaperSignalRepository,
    { PAPER_MARKET_REGIME_FILTER: false, PAPER_ATR_STOP: false },
  );
  return { service, candles, signals };
}

describe('PaperSignalService', () => {
  it('uses the event snapshot and only earlier candles on the same timeframe', async () => {
    const { service, candles, signals } = setup(
      Array.from({ length: 26 }, (_, index) => candle(index + 4, 10)),
    );

    await service.evaluate('42', event);

    expect(candles.range).toHaveBeenCalledWith(7, '1m', 3 * minute, 30 * minute);
    expect(signals.save).toHaveBeenCalledWith(expect.objectContaining({
      event_id: '42',
      symbol_id: 7,
      open_time: 30 * minute,
      action: 'open_long',
    }));
  });

  it('records no signal if history has a gap within the EMA warm-up', async () => {
    const { service, signals } = setup(
      Array.from({ length: 27 }, (_, index) => candle(index + 3, 10))
        .filter(({ openTime }) => openTime !== 10 * minute),
    );

    await service.evaluate('42', event);

    expect(signals.save).toHaveBeenCalledWith(expect.objectContaining({
      action: null,
      reason: 'Insufficient contiguous candle history',
    }));
  });

  it('skips events whose result has already been saved', async () => {
    const { service, candles, signals } = setup([], true);

    await service.evaluate('42', event);

    expect(candles.range).not.toHaveBeenCalled();
    expect(signals.save).not.toHaveBeenCalled();
  });
});
