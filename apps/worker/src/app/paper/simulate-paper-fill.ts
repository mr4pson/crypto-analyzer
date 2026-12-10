import type { PaperFillSimulation } from '@crypto-analyzer/data-access';

const ORDER_BUDGET = 100;
const TAKER_FEE = 0.001;
const SLIPPAGE = 0.0005;
const QUANTITY_SCALE = 1e12;

export const simulatePaperFill: PaperFillSimulation = (action, open, lastFill) => {
  if (!Number.isFinite(open) || open <= 0) return null;

  if (action === 'open_long' && lastFill?.side !== 'buy') {
    const price = open * (1 + SLIPPAGE);
    const quantity = Math.floor(ORDER_BUDGET / (price * (1 + TAKER_FEE)) * QUANTITY_SCALE)
      / QUANTITY_SCALE;
    if (quantity <= 0) return null;
    return {
      side: 'buy', market_open: open, price, quantity,
      fee: quantity * price * TAKER_FEE, realized_pnl: null,
    };
  }

  if (action === 'close_long' && lastFill?.side === 'buy') {
    const price = open * (1 - SLIPPAGE);
    const quantity = Number(lastFill.quantity);
    const fee = quantity * price * TAKER_FEE;
    const entryCost = quantity * Number(lastFill.price) + Number(lastFill.fee);
    return {
      side: 'sell', market_open: open, price, quantity, fee,
      realized_pnl: quantity * price - fee - entryCost,
    };
  }

  return null;
};
