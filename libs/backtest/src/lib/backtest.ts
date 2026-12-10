import type {
  Candle,
  FeeModel,
  Position,
  Timeframe,
} from '@crypto-analyzer/core';
import type { MarketContext, Strategy } from '@crypto-analyzer/strategy';

export interface BacktestConfig {
  symbol: string;
  timeframe: Timeframe;
  initialCash: number;
  fees: FeeModel;
  /** Fraction of equity invested per entry (0..1). */
  positionFraction: number;
}

export interface BacktestTrade {
  entryTime: number;
  exitTime: number;
  entryPrice: number;
  exitPrice: number;
  quantity: number;
  pnl: number;
}

export interface BacktestResult {
  trades: BacktestTrade[];
  finalEquity: number;
  returnPct: number;
  maxDrawdownPct: number;
  buyAndHoldReturnPct: number;
  metrics: BacktestMetrics;
}

export interface BacktestMetrics {
  tradeCount: number;
  winRatePct: number | null;
  profitFactor: number | null;
  /** Mean net P&L per closed trade, in quote currency. */
  expectancy: number | null;
  /** Per-candle ratio with a zero risk-free rate. */
  sharpePerBar: number | null;
}

/**
 * Minimal long-only backtest. Decisions use the candle that just closed;
 * fills happen at the NEXT candle's open (no look-ahead), with taker fee and slippage.
 */
export function runBacktest(
  strategy: Strategy,
  candles: readonly Candle[],
  cfg: BacktestConfig,
): BacktestResult {
  let cash = cfg.initialCash;
  let position: Position | null = null;
  const trades: BacktestTrade[] = [];
  const equity = [cfg.initialCash];
  let peak = cfg.initialCash;
  let maxDd = 0;

  const equityAt = (price: number) =>
    cash + (position ? position.quantity * price : 0);

  for (let i = 0; i < candles.length - 1; i++) {
    const next = candles[i + 1];
    const ctx: MarketContext = {
      symbol: cfg.symbol,
      now: candles[i].openTime,
      candles: (_tf, count) => {
        const offset = Math.trunc(-count);
        const start = offset < 0 ? Math.max(0, i + 1 + offset) : offset;
        return candles.slice(start, i + 1);
      },
      position,
      equity: equityAt(candles[i].close),
    };
    const signal = strategy.onCandle(ctx);

    if (signal?.action === 'open_long' && !position) {
      const price = next.open * (1 + cfg.fees.slippage);
      const budget = cash * cfg.positionFraction;
      const quantity = budget / (price * (1 + cfg.fees.takerFee));
      cash -= quantity * price * (1 + cfg.fees.takerFee);
      position = {
        symbol: cfg.symbol,
        side: 'long',
        quantity,
        entryPrice: price,
        openedAt: next.openTime,
      };
    } else if (signal?.action === 'close_long' && position) {
      const price = next.open * (1 - cfg.fees.slippage);
      const proceeds = position.quantity * price * (1 - cfg.fees.takerFee);
      const cost =
        position.quantity * position.entryPrice * (1 + cfg.fees.takerFee);
      cash += proceeds;
      trades.push({
        entryTime: position.openedAt,
        exitTime: next.openTime,
        entryPrice: position.entryPrice,
        exitPrice: price,
        quantity: position.quantity,
        pnl: proceeds - cost,
      });
      position = null;
    }

    const eq = equityAt(next.close);
    equity.push(eq);
    peak = Math.max(peak, eq);
    maxDd = Math.max(maxDd, (peak - eq) / peak);
  }

  const last = candles[candles.length - 1];
  const first = candles[0];
  const finalEquity = last ? equityAt(last.close) : cfg.initialCash;
  return {
    trades,
    finalEquity,
    returnPct: ((finalEquity - cfg.initialCash) / cfg.initialCash) * 100,
    maxDrawdownPct: maxDd * 100,
    buyAndHoldReturnPct:
      first && last ? ((last.close - first.open) / first.open) * 100 : 0,
    metrics: summarizePerformance(trades, equity),
  };
}

function summarizePerformance(
  trades: readonly BacktestTrade[],
  equity: readonly number[],
): BacktestMetrics {
  let wins = 0;
  let grossProfit = 0;
  let grossLoss = 0;
  for (const { pnl } of trades) {
    if (pnl > 0) {
      wins++;
      grossProfit += pnl;
    } else {
      grossLoss -= pnl;
    }
  }
  return {
    tradeCount: trades.length,
    winRatePct: trades.length ? (wins / trades.length) * 100 : null,
    profitFactor: grossLoss > 0 ? grossProfit / grossLoss : null,
    expectancy: trades.length ? (grossProfit - grossLoss) / trades.length : null,
    sharpePerBar: sharpePerBar(equity),
  };
}

function sharpePerBar(equity: readonly number[]): number | null {
  if (equity.length < 3 || equity.some((value) => value <= 0)) return null;
  const returns = equity
    .slice(1)
    .map((value, index) => value / equity[index] - 1);
  const mean = returns.reduce((sum, value) => sum + value, 0) / returns.length;
  const variance =
    returns.reduce((sum, value) => sum + (value - mean) ** 2, 0) /
    (returns.length - 1);
  return variance > 0 ? mean / Math.sqrt(variance) : null;
}
