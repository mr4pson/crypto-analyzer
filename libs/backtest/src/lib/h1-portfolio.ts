import { PAPER_SPOT_FEES, roundSpotAmount } from '@crypto-analyzer/core';
import { seededRandom } from './research-random';

export const UTC_DAY_MS = 86_400_000;
export const H1_INITIAL_CASH = 1_000;
const BASKET_SIZE = 15;
const VOLUME_DAYS = 30;

export type H1Bar = readonly [
  firstTrade: number, open: number, lastTrade: number, close: number, quoteVolume: number,
];

export interface H1Day {
  openTime: number;
  markets: Readonly<Record<string, H1Bar>>;
}

export interface H1Delisting {
  symbol: string;
  announcedAt: number;
  effectiveAt: number;
  resumedAt?: number;
}

export interface H1Rebalance {
  openTime: number;
  basket: readonly string[];
  weights: ReadonlyMap<string, number>;
}

export interface H1Basket extends Pick<H1Rebalance, 'openTime' | 'basket'> {
  quoteTurnover: readonly number[];
  eligibleMarkets: number;
}

export interface H1Settings {
  momentumDays: number;
  volatilityDays: number;
}

export const H1_SETTINGS: readonly H1Settings[] = [
  { momentumDays: 60, volatilityDays: 40 },
  { momentumDays: 20, volatilityDays: 40 },
  { momentumDays: 120, volatilityDays: 40 },
  { momentumDays: 60, volatilityDays: 20 },
  { momentumDays: 60, volatilityDays: 60 },
];

type Holding = { quantity: number; cashFlow: number; lastClose: number };

function noticeAt(notices: ReadonlyMap<string, H1Delisting>, symbol: string, time: number) {
  const notice = notices.get(symbol);
  return notice && time < (notice.resumedAt ?? Infinity) ? notice : undefined;
}

export function checkH1Tape(days: readonly H1Day[], notices: readonly H1Delisting[]): void {
  for (const [index, day] of days.entries()) {
    if (!Number.isSafeInteger(day.openTime) || day.openTime % UTC_DAY_MS
        || (index > 0 && day.openTime - days[index - 1].openTime !== UTC_DAY_MS)) {
      throw new Error('H1 needs consecutive UTC trading days');
    }
    for (const [symbol, bar] of Object.entries(day.markets)) {
      const [first, open, last, close, volume] = bar;
      if (!symbol.endsWith('-USDT') || !Number.isSafeInteger(first) || !Number.isSafeInteger(last)
          || first < day.openTime || last < first || last >= day.openTime + UTC_DAY_MS
          || ![open, close, volume].every((value) => Number.isFinite(value) && value > 0)) {
        throw new Error(`Invalid H1 bar for ${symbol} on ${day.openTime}`);
      }
    }
  }
  const seen = new Set<string>();
  for (const { symbol, announcedAt, effectiveAt } of notices) {
    if (seen.has(symbol) || !Number.isSafeInteger(announcedAt) || !Number.isSafeInteger(effectiveAt)
        || announcedAt >= effectiveAt || !symbol.endsWith('-USDT')) {
      throw new Error(`Invalid or duplicate notice for ${symbol}`);
    }
    seen.add(symbol);
  }
  for (const { symbol, effectiveAt, resumedAt } of notices) {
    if (resumedAt !== undefined && (!Number.isSafeInteger(resumedAt) || resumedAt <= effectiveAt)) {
      throw new Error(`Invalid resumption for ${symbol}`);
    }
  }
}

export function reconstructH1Basket(
  days: readonly H1Day[], from: number, notices: readonly H1Delisting[],
): H1Basket[] {
  const bySymbol = new Map(notices.map((notice) => [notice.symbol, notice]));
  const schedule: H1Basket[] = [];
  for (const [index, day] of days.entries()) {
    if (day.openTime < from || new Date(day.openTime).getUTCDay() !== 1) continue;
    if (index < VOLUME_DAYS) throw new Error('Insufficient H1 basket warmup');
    const history = days.slice(index - VOLUME_DAYS, index);
    const ranked = Object.keys(history[VOLUME_DAYS - 1].markets).flatMap((symbol) => {
      if ((noticeAt(bySymbol, symbol, day.openTime)?.announcedAt ?? Infinity) <= day.openTime) return [];
      let volume = 0;
      for (const previous of history) {
        const bar = previous.markets[symbol];
        if (!bar) return [];
        volume += bar[4];
      }
      return [{ symbol, volume }];
    }).sort((a, b) => b.volume - a.volume || (a.symbol < b.symbol ? -1 : 1));
    const selected = ranked.slice(0, BASKET_SIZE);
    schedule.push({ openTime: day.openTime, basket: selected.map(({ symbol }) => symbol),
      quoteTurnover: selected.map(({ volume }) => volume), eligibleMarkets: ranked.length });
  }
  return schedule;
}

/** Only closes and volumes strictly before the execution day enter a target. */
export function h1Schedule(
  days: readonly H1Day[], baskets: readonly H1Basket[], settings: H1Settings,
): H1Rebalance[] {
  const lookback = Math.max(settings.momentumDays, settings.volatilityDays);
  const indexByDay = new Map(days.map(({ openTime }, index) => [openTime, index]));
  return baskets.map(({ openTime, basket }) => {
    const index = indexByDay.get(openTime) ?? -1;
    if (index <= lookback) throw new Error('Insufficient H1 signal warmup');
    const weights = new Map<string, number>();
    for (const symbol of basket) {
      const closes = days.slice(index - lookback - 1, index).map((row) => row.markets[symbol]?.[3]);
      if (closes.some((close) => close === undefined)) continue;
      const last = closes.length - 1;
      if (closes[last] <= closes[last - settings.momentumDays]) continue;
      const recent = closes.slice(-settings.volatilityDays - 1);
      const returns = recent.slice(1).map((close, dayIndex) => close / recent[dayIndex] - 1);
      const mean = returns.reduce((sum, value) => sum + value, 0) / returns.length;
      const squares = returns.reduce((sum, value) => sum + (value - mean) ** 2, 0);
      const volatility = Math.sqrt(365 * squares / (returns.length - 1));
      weights.set(symbol, Math.min(0.15, 0.20 / (BASKET_SIZE * Math.max(0.05, volatility))));
    }
    const gross = [...weights.values()].reduce((sum, weight) => sum + weight, 0);
    if (gross > 0.60) for (const [symbol, weight] of weights) weights.set(symbol, weight * 0.60 / gross);
    return { openTime, basket, weights };
  });
}

export function randomizeH1(schedule: readonly H1Rebalance[], seed: number): H1Rebalance[] {
  const random = seededRandom(seed);
  return schedule.map((rebalance) => {
    const remaining = [...rebalance.basket];
    const weights = new Map<string, number>();
    for (const weight of rebalance.weights.values()) {
      const [symbol] = remaining.splice(Math.floor(random() * remaining.length), 1);
      weights.set(symbol, weight);
    }
    return { ...rebalance, weights };
  });
}

/** Cash account shared by all sleeves. No terminal fill and no unverified last-price exits. */
export function runH1Portfolio(
  days: readonly H1Day[], schedule: readonly H1Rebalance[], notices: readonly H1Delisting[], costScale: 1 | 2,
) {
  const positions = new Map<string, Holding>();
  const byDate = new Map(schedule.map((target) => [target.openTime, target.weights]));
  const bySymbol = new Map(notices.map((notice) => [notice.symbol, notice]));
  const closedPnl: number[] = [];
  const delistings: { symbol: string; time: number; reason: 'sale' | 'write-off' }[] = [];
  const feeRate = PAPER_SPOT_FEES.takerFee * costScale;
  const slippage = PAPER_SPOT_FEES.slippage * costScale;
  let cash: number = H1_INITIAL_CASH;
  let fees = 0;
  let slippageCost = 0;
  let turnover = 0;
  let fills = 0;

  function trade(open: number, quantity: number, side: 1 | -1) {
    const price = roundSpotAmount(open * (1 + side * slippage));
    const fee = roundSpotAmount(quantity * price * feeRate);
    const change = -side * quantity * price - fee;
    cash += change;
    fees += fee;
    slippageCost += quantity * Math.abs(price - open);
    turnover += quantity * price;
    fills++;
    return change;
  }

  function sell(symbol: string, holding: Holding, open: number, quantity: number) {
    if (quantity > 0) holding.cashFlow += trade(open, quantity, -1);
    holding.quantity -= quantity;
    if (!holding.quantity) {
      positions.delete(symbol);
      closedPnl.push(holding.cashFlow);
    }
  }

  function writeOff(symbol: string, holding: Holding, time: number) {
    closedPnl.push(holding.cashFlow);
    positions.delete(symbol);
    delistings.push({ symbol, time, reason: 'write-off' });
  }

  const equity = days.map(({ openTime, markets }) => {
    const closeTime = openTime + UTC_DAY_MS;
    function applyNotices(firstPhase: boolean) {
      for (const [symbol, holding] of positions) {
        const notice = noticeAt(bySymbol, symbol, openTime);
        if (!notice || notice.announcedAt >= closeTime
            || (notice.announcedAt <= openTime) !== firstPhase) continue;
        const bar = markets[symbol];
        if (bar && bar[0] >= notice.announcedAt && bar[0] < notice.effectiveAt) {
          sell(symbol, holding, bar[1], holding.quantity);
          delistings.push({ symbol, time: bar[0], reason: 'sale' });
        } else if (notice.effectiveAt < closeTime) {
          writeOff(symbol, holding, notice.effectiveAt);
        }
      }
    }
    applyNotices(true);

    const target = byDate.get(openTime);
    if (target) {
      let openingEquity = cash;
      for (const [symbol, holding] of positions) {
        openingEquity += holding.quantity * (markets[symbol]?.[1] ?? holding.lastClose);
      }

      const desired = new Map<string, number>();
      for (const [symbol, weight] of target) {
        const bar = markets[symbol];
        if (bar && bar[0] < (noticeAt(bySymbol, symbol, bar[0])?.announcedAt ?? Infinity)) {
          desired.set(symbol, Math.floor(weight * openingEquity / bar[1] * 1e12) / 1e12);
        }
      }
      for (const [symbol, holding] of positions) {
        const bar = markets[symbol];
        const excess = holding.quantity - (desired.get(symbol) ?? 0);
        if (bar && bar[0] < (noticeAt(bySymbol, symbol, bar[0])?.effectiveAt ?? Infinity) && excess > 1e-12) {
          sell(symbol, holding, bar[1], excess);
        }
      }

      const additions = [...desired].flatMap(([symbol, quantity]) => {
        const increment = quantity - (positions.get(symbol)?.quantity ?? 0);
        const price = markets[symbol][1];
        return increment > 1e-12 ? [{ symbol, increment, price }] : [];
      });
      const required = additions.reduce((sum, { price, increment }) =>
        sum + increment * roundSpotAmount(price * (1 + slippage)) * (1 + feeRate), 0);
      const scale = required > cash ? Math.max(0, cash / required) : 1;
      for (const { symbol, increment, price } of additions) {
        const quantity = Math.floor(increment * scale * 1e12) / 1e12;
        if (!quantity) continue;
        const holding = positions.get(symbol) ?? { quantity: 0, cashFlow: 0, lastClose: price };
        holding.quantity += quantity;
        holding.cashFlow += trade(price, quantity, 1);
        positions.set(symbol, holding);
      }
    }
    applyNotices(false);

    let value = cash;
    for (const [symbol, holding] of positions) {
      const bar = markets[symbol];
      if (bar) holding.lastClose = bar[3];
      else if ((noticeAt(bySymbol, symbol, openTime)?.announcedAt ?? Infinity) >= closeTime) {
        throw new Error(`Unverified trading gap for held ${symbol} on ${new Date(openTime).toISOString()}`);
      }
      value += holding.quantity * holding.lastClose;
    }
    return { openTime, equity: value };
  });
  return { equity, cash, fees, slippageCost, turnover, fills, closedPnl, delistings };
}
