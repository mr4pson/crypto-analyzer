import type {
  Balance,
  Candle,
  OrderRequest,
  OrderResult,
  Position,
  Timeframe,
} from '@crypto-analyzer/core';

export type Unsubscribe = () => void;

export interface CandleSubscriptionOptions {
  /** Replay closed candles starting at this UTC openTime, inclusive. */
  from?: number;
  onError?: (error: unknown) => void;
}

/** Source of market data (exchange REST/WS, database, file...). */
export interface MarketDataPort {
  history(
    symbol: string,
    tf: Timeframe,
    from: number,
    to: number,
  ): Promise<Candle[]>;
  /** Emits closed candles and waits for any promise returned by the listener. */
  subscribeCandles(
    symbol: string,
    tf: Timeframe,
    cb: (c: Candle) => unknown,
    options?: CandleSubscriptionOptions,
  ): Unsubscribe;
}

/**
 * Order execution. Implementations: Simulated (backtest), Paper, Live.
 * The strategy and risk code must depend only on this interface.
 */
export interface ExecutionPort {
  readonly mode: 'simulated' | 'paper' | 'live';
  placeOrder(req: OrderRequest): Promise<OrderResult>;
  cancelOrder(clientOrderId: string): Promise<void>;
  getPosition(symbol: string): Promise<Position | null>;
  getBalance(): Promise<Balance>;
}
