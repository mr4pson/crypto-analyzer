export type Side = 'buy' | 'sell';

export type SignalAction =
  'open_long' | 'close_long' | 'open_short' | 'close_short';

/** Output of a Strategy. Not an order: it must pass the risk manager first. */
export interface Signal {
  symbol: string;
  action: SignalAction;
  reason: string;
  stopLoss?: number;
  /** Absolute distance in quote units, applied to the actual entry fill price. */
  stopDistance?: number;
  takeProfit?: number;
  confidence?: number;
}

export interface Position {
  symbol: string;
  side: 'long' | 'short';
  quantity: number;
  entryPrice: number;
  openedAt: number;
}

export interface OrderRequest {
  /** Required for idempotency: the same id must never create two orders. */
  clientOrderId: string;
  symbol: string;
  side: Side;
  type: 'market' | 'limit';
  quantity: number;
  price?: number;
  stopLoss?: number;
  takeProfit?: number;
}

export interface OrderResult {
  clientOrderId: string;
  exchangeOrderId?: string;
  status: 'filled' | 'partially_filled' | 'open' | 'rejected' | 'canceled';
  filledQuantity: number;
  averagePrice?: number;
  fee?: number;
}

export interface Balance {
  currency: string;
  free: number;
  total: number;
}

/** Trading fees as fractions (0.001 = 0.1%). */
export interface FeeModel {
  makerFee: number;
  takerFee: number;
  /** Extra adverse price movement per fill as a fraction. */
  slippage: number;
}
