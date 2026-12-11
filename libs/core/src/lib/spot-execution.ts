import type { Candle } from './candle';
import { getRiskProfileSpec, type RiskProfileSpec } from './risk-profile';
import type { FeeModel, Side, SignalAction } from './trading';

export const PAPER_REFERENCE_CAPITAL = 1_000;
const LEGACY_STOP_DISTANCE = getRiskProfileSpec('conservative').stopDistance;
export const PAPER_SPOT_FEES: Readonly<FeeModel> = { makerFee: 0, takerFee: 0.001, slippage: 0.0005 };
export const SPOT_EXECUTION_VERSION = 'spot-v1';
const QUANTITY_SCALE = 1e12;

export type SpotRejectionReason =
  | 'invalid_market_price'
  | 'unsupported_market'
  | 'unsupported_action'
  | 'position_already_open'
  | 'no_open_position'
  | 'position_stopped'
  | 'manual_pause'
  | 'daily_loss_limit'
  | 'drawdown_limit'
  | 'position_limit'
  | 'exposure_limit'
  | 'insufficient_cash'
  | 'invalid_stop_distance'
  | 'position_too_small';

export type SpotEntryBlock = Extract<SpotRejectionReason, 'manual_pause' | 'daily_loss_limit' | 'drawdown_limit'>;
export type SpotExposure = { positions: number; cost: number; availableCash: number };

export interface SpotFill {
  side: Side;
  market_open: number;
  price: number;
  quantity: number;
  fee: number;
  stop_price: number;
  execution_reason: 'signal' | 'stop_loss';
  realized_pnl: number | null;
}

type Position = { price: number | string; quantity: number | string; fee: number | string; stop_price: number | string | null };

export type SpotFillSimulation = (input: {
  action: SignalAction | null;
  candle: Candle;
  position: Position | undefined;
  exposure: SpotExposure | null;
  stopDistance?: number;
  entryRiskRejection?: SpotEntryBlock;
}) => { fills: SpotFill[]; rejection?: SpotRejectionReason };

export function createSpotFillSimulator(
  spec: RiskProfileSpec,
  { initialCapital = PAPER_REFERENCE_CAPITAL, fees = PAPER_SPOT_FEES, positionFraction = 1 }:
    { initialCapital?: number; fees?: Readonly<FeeModel>; positionFraction?: number } = {},
): SpotFillSimulation {
  const maxExposure = initialCapital * spec.maxExposureFraction;
  const { takerFee, slippage } = fees;

  function sell(open: number, priceBeforeSlippage: number, position: Position,
    stop: number, reason: SpotFill['execution_reason']): SpotFill {
    const price = roundSpotAmount(priceBeforeSlippage * (1 - slippage));
    const quantity = Number(position.quantity);
    const fee = roundSpotAmount(quantity * price * takerFee);
    const entryCost = quantity * Number(position.price) + Number(position.fee);
    return {
      side: 'sell', market_open: open, price, quantity, fee, stop_price: stop,
      execution_reason: reason, realized_pnl: roundSpotAmount(quantity * price - fee - entryCost),
    };
  }

  return ({ action, candle, position, exposure, stopDistance, entryRiskRejection }) => {
    const { open, low } = candle;
    if (!Number.isFinite(open) || open <= 0) {
      return action ? { fills: [], rejection: 'invalid_market_price' } : { fills: [] };
    }

    if (position) {
      const stop = Number(position.stop_price ?? stopPrice(Number(position.price), LEGACY_STOP_DISTANCE));
      if (open <= stop) {
        const fills = [sell(open, open, position, stop, 'stop_loss')];
        return action ? { fills, rejection: 'position_stopped' } : { fills };
      }
      if (action === 'close_long') return { fills: [sell(open, open, position, stop, 'signal')] };

      const fills = low <= stop ? [sell(open, stop, position, stop, 'stop_loss')] : [];
      if (action === 'open_long') return { fills, rejection: 'position_already_open' };
      return action ? { fills, rejection: 'unsupported_action' } : { fills };
    }

    if (!action) return { fills: [] };
    if (action === 'close_long') return { fills: [], rejection: 'no_open_position' };
    if (action !== 'open_long') return { fills: [], rejection: 'unsupported_action' };
    if (entryRiskRejection) return { fills: [], rejection: entryRiskRejection };
    if (!exposure) return { fills: [], rejection: 'unsupported_market' };
    if (exposure.positions >= spec.maxPositions) return { fills: [], rejection: 'position_limit' };
    const remainingExposure = maxExposure - exposure.cost;
    if (remainingExposure <= 0) return { fills: [], rejection: 'exposure_limit' };
    if (exposure.availableCash <= 0) return { fills: [], rejection: 'insufficient_cash' };
    const available = Math.min(remainingExposure, exposure.availableCash * positionFraction);

    const price = roundSpotAmount(open * (1 + slippage));
    const stop = stopDistance === undefined
      ? stopPrice(price, spec.stopDistance)
      : roundSpotAmount(price - stopDistance);
    if (!Number.isFinite(stop) || stop <= 0 || stop >= price) return { fills: [], rejection: 'invalid_stop_distance' };
    const entryCost = price * (1 + takerFee);
    const stopProceeds = stop * (1 - slippage) * (1 - takerFee);
    const maxRiskQuantity = initialCapital * spec.riskFraction / (entryCost - stopProceeds);
    const quantity = Math.floor(Math.min(maxRiskQuantity, available / entryCost) * QUANTITY_SCALE)
      / QUANTITY_SCALE;
    if (quantity <= 0) return { fills: [], rejection: 'position_too_small' };

    const entry: SpotFill = {
      side: 'buy', market_open: open, price, quantity, fee: roundSpotAmount(quantity * price * takerFee),
      stop_price: stop, execution_reason: 'signal', realized_pnl: null,
    };
    const fills = [entry];
    if (low <= stop) fills.push(sell(open, stop, entry, stop, 'stop_loss'));
    return { fills };
  };
}

function stopPrice(entryPrice: number, stopDistance: number): number {
  return roundSpotAmount(entryPrice * (1 - stopDistance));
}

/** Precision of saved paper fills and portfolio amounts. */
export function roundSpotAmount(value: number): number {
  return Number(value.toFixed(12));
}

export function spotQuote(symbol: string): string | undefined {
  return /^[^/:]+\/([A-Z0-9]{1,32})$/i.exec(symbol)?.[1].toUpperCase();
}

export function spotDrawdownReached(equity: number, peak: number, maxPct: number): boolean {
  return roundSpotAmount(peak - equity) >= roundSpotAmount(peak * maxPct / 100);
}
