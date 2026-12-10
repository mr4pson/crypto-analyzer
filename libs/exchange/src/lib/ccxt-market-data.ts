import * as ccxt from 'ccxt';
import {
  timeframeToMs,
  type Candle,
  type Timeframe,
} from '@crypto-analyzer/core';
import type {
  CandleSubscriptionOptions,
  MarketDataPort,
  Unsubscribe,
} from './ports';
import { paginateCandles } from './paginate';

/** Minimal slice of a CCXT exchange that we use (eases testing). */
export interface OhlcvSource {
  fetchOHLCV(
    symbol: string,
    timeframe: string,
    since?: number,
    limit?: number,
  ): Promise<unknown[][]>;
}

/** Creates a public (no API keys) CCXT exchange with rate limiting enabled. */
export function createPublicExchange(id: string): OhlcvSource {
  // At runtime `ccxt.exchanges` is an array of ids; its typings describe an id->class map.
  const registry = ccxt.exchanges as unknown;
  const ids = Array.isArray(registry)
    ? (registry as string[])
    : Object.keys(registry as object);
  if (!ids.includes(id)) {
    throw new Error(
      `Unknown exchange "${id}". Use a CCXT exchange id such as binance, bybit, okx.`,
    );
  }
  const Ctor = (
    ccxt as unknown as Record<string, new (config: object) => OhlcvSource>
  )[id];
  return new Ctor({ enableRateLimit: true });
}

export interface CcxtMarketDataOptions {
  pageSize?: number;
  /** Polling period of subscribeCandles (candles on minute/hour horizons need no websocket). */
  pollIntervalMs?: number;
  onError?: (err: unknown) => void;
  now?: () => number;
}

export class CcxtMarketData implements MarketDataPort {
  constructor(
    private readonly source: OhlcvSource,
    private readonly options: CcxtMarketDataOptions = {},
  ) {}

  private readonly nowMs = () => (this.options.now ?? Date.now)();

  private page(symbol: string, tf: Timeframe) {
    return async (since: number, limit: number): Promise<Candle[]> => {
      const rows = await this.source.fetchOHLCV(symbol, tf, since, limit);
      return rows.map(toCandle).sort((a, b) => a.openTime - b.openTime);
    };
  }

  /** Closed candles in [from, to), delivered page by page (so callers can persist progress). */
  historyPages(
    symbol: string,
    tf: Timeframe,
    from: number,
    to: number,
  ): AsyncGenerator<Candle[]> {
    return paginateCandles(this.page(symbol, tf), from, to, timeframeToMs(tf), {
      limit: this.options.pageSize ?? 1000,
      now: this.nowMs(),
    });
  }

  async history(
    symbol: string,
    tf: Timeframe,
    from: number,
    to: number,
  ): Promise<Candle[]> {
    const all: Candle[] = [];
    for await (const page of this.historyPages(symbol, tf, from, to))
      all.push(...page);
    return all;
  }

  subscribeCandles(
    symbol: string,
    tf: Timeframe,
    cb: (c: Candle) => unknown,
    options: CandleSubscriptionOptions = {},
  ): Unsubscribe {
    const tfMs = timeframeToMs(tf);
    const fetchPage = this.page(symbol, tf);
    let nextOpenTime = options.from;
    let stopped = false;
    let running = false;

    const tick = async () => {
      if (running || stopped) return;
      running = true;
      try {
        const now = this.nowMs();
        if (nextOpenTime === undefined) {
          const recent = await fetchPage(now - 5 * tfMs, 10);
          const last = recent.filter((c) => c.openTime + tfMs <= now).pop();
          if (last) nextOpenTime = last.openTime + tfMs;
          return;
        }

        // An openTime at now - tfMs belongs to the latest fully closed candle.
        const to = now - tfMs + 1;
        for await (const page of this.historyPages(symbol, tf, nextOpenTime, to)) {
          for (const candle of page) {
            if (stopped) return;
            if (candle.openTime < nextOpenTime) continue;
            await cb(candle);
            nextOpenTime = candle.openTime + tfMs;
          }
          if (stopped) return;
        }
      } catch (err) {
        if (!stopped) (options.onError ?? this.options.onError)?.(err);
      } finally {
        running = false;
      }
    };

    void tick();
    const timer = setInterval(
      () => void tick(),
      this.options.pollIntervalMs ?? 15_000,
    );
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }
}

function toCandle(row: unknown[]): Candle {
  return {
    openTime: Number(row[0]),
    open: Number(row[1]),
    high: Number(row[2]),
    low: Number(row[3]),
    close: Number(row[4]),
    volume: Number(row[5]),
  };
}
