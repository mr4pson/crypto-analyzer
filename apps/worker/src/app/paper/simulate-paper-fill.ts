import { getRiskProfileSpec, type RiskProfileId, type RiskProfileSpec } from '@crypto-analyzer/core';
import type { PaperFillSimulation } from '@crypto-analyzer/data-access';

export const PAPER_REFERENCE_CAPITAL = 1_000;
const LEGACY_STOP_DISTANCE = getRiskProfileSpec('conservative').stopDistance;
const TAKER_FEE = 0.001;
const SLIPPAGE = 0.0005;
const QUANTITY_SCALE = 1e12;

type Simulation = ReturnType<PaperFillSimulation>;
type Fill = Simulation['fills'][number];
type Position = NonNullable<Parameters<PaperFillSimulation>[0]['position']>;

export function createPaperFillSimulator(profileOrSpec: RiskProfileId | RiskProfileSpec): PaperFillSimulation {
  const spec = typeof profileOrSpec === 'string' ? getRiskProfileSpec(profileOrSpec) : profileOrSpec;
  const maxExposure = PAPER_REFERENCE_CAPITAL * spec.maxExposureFraction;

  function sell(open: number, priceBeforeSlippage: number, position: Position,
    stop: number, reason: Fill['execution_reason']): Fill {
    const price = priceBeforeSlippage * (1 - SLIPPAGE);
    const quantity = Number(position.quantity);
    const fee = quantity * price * TAKER_FEE;
    const entryCost = quantity * Number(position.price) + Number(position.fee);
    return {
      side: 'sell', market_open: open, price, quantity, fee, stop_price: stop,
      execution_reason: reason, realized_pnl: quantity * price - fee - entryCost,
    };
  }

  return ({ action, candle, position, exposure, entryRiskRejection }) => {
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
    const available = Math.min(remainingExposure, exposure.availableCash);

    const price = open * (1 + SLIPPAGE);
    const stop = stopPrice(price, spec.stopDistance);
    const entryCost = price * (1 + TAKER_FEE);
    const stopProceeds = stop * (1 - SLIPPAGE) * (1 - TAKER_FEE);
    const maxRiskQuantity = PAPER_REFERENCE_CAPITAL * spec.riskFraction / (entryCost - stopProceeds);
    const quantity = Math.floor(Math.min(maxRiskQuantity, available / entryCost) * QUANTITY_SCALE)
      / QUANTITY_SCALE;
    if (quantity <= 0) return { fills: [], rejection: 'position_too_small' };

    const entry: Fill = {
      side: 'buy', market_open: open, price, quantity, fee: quantity * price * TAKER_FEE,
      stop_price: stop, execution_reason: 'signal', realized_pnl: null,
    };
    const fills = [entry];
    if (low <= stop) fills.push(sell(open, stop, entry, stop, 'stop_loss'));
    return { fills };
  };
}

function stopPrice(entryPrice: number, stopDistance: number): number {
  return Number((entryPrice * (1 - stopDistance)).toFixed(12));
}

/** Default conservative simulator (spot 1x, 0.5% risk per trade, 60% max exposure, 3 positions). */
export const simulatePaperFill: PaperFillSimulation = createPaperFillSimulator('conservative');
