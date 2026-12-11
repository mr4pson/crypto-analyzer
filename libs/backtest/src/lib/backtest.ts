import {
  createSpotFillSimulator, roundSpotAmount, spotDrawdownReached, spotQuote, SPOT_EXECUTION_VERSION, timeframeToMs,
  type Candle, type FeeModel, type Position, type RiskProfileSpec, type SpotEntryBlock,
  type SpotFill, type SpotRejectionReason, type Timeframe,
} from '@crypto-analyzer/core';
import type { MarketContext, Strategy } from '@crypto-analyzer/strategy';

export interface BacktestConfig {
  symbol: string;
  timeframe: Timeframe;
  initialCash: number;
  fees: FeeModel;
  /** Additional cap as a fraction of available cash (0..1). */
  positionFraction: number;
  /** Leading candles used only as indicator context, before the first possible fill. */
  warmupCandles?: number;
  /** Snapshot attached to new requests. Queued historical requests may omit it. */
  execution?: { version: typeof SPOT_EXECUTION_VERSION; profile: RiskProfileSpec };
}

export interface BacktestTrade {
  entryTime: number;
  exitTime: number;
  entryPrice: number;
  exitPrice: number;
  quantity: number;
  pnl: number;
  entryFee?: number;
  exitFee?: number;
  stopPrice?: number;
  exitReason?: SpotFill['execution_reason'];
}

export interface BacktestResult {
  trades: BacktestTrade[];
  finalEquity: number;
  returnPct: number;
  maxDrawdownPct: number;
  buyAndHoldReturnPct: number;
  metrics: BacktestMetrics;
  fillCount?: number;
  rejections?: Partial<Record<SpotRejectionReason, number>>;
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
  if (cfg.execution) return runSpotBacktest(strategy, candles, cfg, cfg.execution.profile);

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
  return summarizeRun(cfg.initialCash, candles, trades, equity, last ? equityAt(last.close) : cfg.initialCash, maxDd * 100);
}

function runSpotBacktest(
  strategy: Strategy, candles: readonly Candle[], cfg: BacktestConfig, profile: RiskProfileSpec,
): BacktestResult {
  const simulate = createSpotFillSimulator(profile, {
    initialCapital: cfg.initialCash, fees: cfg.fees, positionFraction: cfg.positionFraction,
  });
  const step = timeframeToMs(cfg.timeframe);
  const dayMs = timeframeToMs('1d');
  const dailyLimit = roundSpotAmount(cfg.initialCash * profile.dailyLossFraction);
  const trades: BacktestTrade[] = [];
  const equity = [cfg.initialCash];
  const rejections: Partial<Record<SpotRejectionReason, number>> = {};
  const quote = spotQuote(cfg.symbol);
  let entry: (SpotFill & { time: number }) | undefined;
  let peak = cfg.initialCash;
  let maxDrawdownPct = 0;
  let markedEquity = cfg.initialCash;
  let totalPnl = 0;
  let dayPnl = 0;
  let day = -1;
  let halted = false;
  let fillCount = 0;
  let firstContiguous = 0;
  let mark = 0;

  for (let index = 1; index < candles.length; index++) {
    const previous = candles[index - 1];
    const candle = candles[index];
    const contiguous = candle.openTime - previous.openTime === step;
    const position: Position | null = entry ? {
      symbol: cfg.symbol, side: 'long', quantity: entry.quantity, entryPrice: entry.price, openedAt: entry.time,
    } : null;
    const signal = contiguous && index >= (cfg.warmupCandles ?? 0) ? strategy.onCandle({
      symbol: cfg.symbol,
      now: previous.openTime,
      candles: (tf, count) => tf === cfg.timeframe && count > 0
        ? candles.slice(Math.max(firstContiguous, index - Math.trunc(count)), index)
        : [],
      position,
      equity: markedEquity,
    }) : null;
    const action = signal?.action ?? null;
    if (!contiguous) firstContiguous = index;

    const nextDay = Math.floor(candle.openTime / dayMs);
    if (day !== nextDay) {
      day = nextDay;
      dayPnl = 0;
      halted = false;
    }
    const openCost = entry ? roundSpotAmount(entry.price * entry.quantity + entry.fee) : 0;
    let entryRiskRejection: SpotEntryBlock | undefined;
    if (!entry && action === 'open_long') {
      if (halted) entryRiskRejection = 'daily_loss_limit';
      else if (spotDrawdownReached(markedEquity, peak, profile.maxDrawdownPct)) entryRiskRejection = 'drawdown_limit';
    }
    const { fills, rejection } = simulate({
      action, candle, position: entry,
      stopDistance: signal?.stopDistance,
      exposure: quote ? { positions: entry ? 1 : 0, cost: openCost, availableCash: cfg.initialCash + totalPnl - openCost } : null,
      entryRiskRejection,
    });
    if (rejection) rejections[rejection] = (rejections[rejection] ?? 0) + 1;
    for (const fill of fills) {
      fillCount++;
      if (fill.side === 'buy') {
        entry = { ...fill, time: candle.openTime };
        mark = fill.price;
      } else if (entry && fill.realized_pnl !== null) {
        totalPnl = roundSpotAmount(totalPnl + fill.realized_pnl);
        dayPnl = roundSpotAmount(dayPnl + fill.realized_pnl);
        halted ||= dayPnl <= -dailyLimit;
        trades.push({
          entryTime: entry.time, exitTime: candle.openTime, entryPrice: entry.price, exitPrice: fill.price,
          quantity: entry.quantity, pnl: fill.realized_pnl, entryFee: entry.fee, exitFee: fill.fee,
          stopPrice: entry.stop_price, exitReason: fill.execution_reason,
        });
        entry = undefined;
      }
    }

    if (candle.close > 0) mark = candle.close;
    const value = entry ? entry.quantity * mark : 0;
    const cost = entry ? entry.quantity * entry.price + entry.fee : 0;
    markedEquity = roundSpotAmount(cfg.initialCash + totalPnl + value - cost);
    equity.push(markedEquity);
    peak = Math.max(peak, markedEquity);
    maxDrawdownPct = Math.max(maxDrawdownPct, (peak - markedEquity) / peak * 100);
  }

  return { ...summarizeRun(cfg.initialCash, candles, trades, equity, markedEquity, maxDrawdownPct), fillCount, rejections };
}

function summarizeRun(
  initialCash: number, candles: readonly Candle[], trades: BacktestTrade[], equity: number[],
  finalEquity: number, maxDrawdownPct: number,
): BacktestResult {
  const first = candles[0];
  const last = candles[candles.length - 1];
  return {
    trades,
    finalEquity,
    returnPct: ((finalEquity - initialCash) / initialCash) * 100,
    maxDrawdownPct,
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
