import { parseEnv } from '@crypto-analyzer/config';
import type { Candle } from '@crypto-analyzer/core';
import type {
  CandleClosedOutboxRepository,
  CandleRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import type { MarketDataPort } from '@crypto-analyzer/exchange';
import { CandleCollector } from './candle-collector';

function setup(setting?: string) {
  const stop = vi.fn();
  const subscribeCandles = vi
    .fn<MarketDataPort['subscribeCandles']>()
    .mockReturnValue(stop);
  const symbols = { ensure: vi.fn().mockResolvedValue(7) };
  const candles = {
    latestOpenTime: vi.fn().mockResolvedValue(120_000),
  };
  const outbox = { save: vi.fn().mockResolvedValue(undefined) };
  const collector = new CandleCollector(
    parseEnv({ MARKET_DATA_SUBSCRIPTIONS: setting }),
    { subscribeCandles },
    symbols as unknown as SymbolRepository,
    candles as unknown as CandleRepository,
    outbox as unknown as CandleClosedOutboxRepository,
  );
  return { collector, subscribeCandles, stop, symbols, outbox };
}

describe('CandleCollector', () => {
  it('is idle when no subscriptions are configured', async () => {
    const { collector, subscribeCandles, symbols } = setup();
    await collector.onApplicationBootstrap();
    expect(subscribeCandles).not.toHaveBeenCalled();
    expect(symbols.ensure).not.toHaveBeenCalled();
  });

  it('resumes after the latest stored candle and waits for writes on shutdown', async () => {
    const { collector, subscribeCandles, stop, symbols, outbox } =
      setup('BTC/USDT@1m');
    await collector.onApplicationBootstrap();
    expect(symbols.ensure).toHaveBeenCalledWith('okx', 'BTC/USDT');
    expect(subscribeCandles).toHaveBeenCalledWith(
      'BTC/USDT',
      '1m',
      expect.any(Function),
      expect.objectContaining({ from: 180_000 }),
    );

    let finish!: () => void;
    outbox.save.mockReturnValueOnce(
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
    );
    const candle: Candle = {
      openTime: 180_000,
      open: 1,
      high: 2,
      low: 1,
      close: 2,
      volume: 3,
    };
    const listener = subscribeCandles.mock.calls[0][2];
    const write = listener(candle);
    const stopped = vi.fn();
    const shutdown = collector.beforeApplicationShutdown().then(stopped);
    expect(outbox.save).toHaveBeenCalledWith(7, {
      exchange: 'okx',
      symbol: 'BTC/USDT',
      timeframe: '1m',
      candle,
    });
    expect(stop).toHaveBeenCalledOnce();
    await Promise.resolve();
    expect(stopped).not.toHaveBeenCalled();
    finish();
    await write;
    await shutdown;
    expect(stopped).toHaveBeenCalledOnce();
  });
});
