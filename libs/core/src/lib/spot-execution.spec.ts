import { getRiskProfileSpec, type RiskProfileId } from './risk-profile';
import { createSpotFillSimulator, type SpotFillSimulation } from './spot-execution';

const createPaperFillSimulator = (id: RiskProfileId) => createSpotFillSimulator(getRiskProfileSpec(id));
const simulatePaperFill = createPaperFillSimulator('conservative');

type Input = Parameters<SpotFillSimulation>[0];

function candle(open: number, low = open) {
  return { openTime: 60_000, open, high: open, low, close: open, volume: 1 };
}

const enter: Input = {
  action: 'open_long', candle: candle(100), position: undefined, exposure: { positions: 0, cost: 0, availableCash: 1000 },
};

describe('simulatePaperFill', () => {
  it('sizes the trade so a stop at the trigger price costs at most 0.5% including both fees', () => {
    const { fills: [buy, stop] } = simulatePaperFill({ ...enter, candle: candle(100, 97) });
    expect(buy).toMatchObject({ side: 'buy', execution_reason: 'signal', stop_price: 98.049 });
    expect(buy.price).toBeCloseTo(100.05);
    expect(stop).toMatchObject({ side: 'sell', execution_reason: 'stop_loss', quantity: buy.quantity });
    expect(stop.price).toBeCloseTo(98.049 * 0.9995);
    expect(stop.realized_pnl).toBeGreaterThanOrEqual(-5);
    expect(stop.realized_pnl).toBeCloseTo(-5, 9);
  });

  it('caps entries by remaining exposure and records rejections at either limit', () => {
    const { fills: [buy] } = simulatePaperFill({ ...enter, exposure: { positions: 2, cost: 550, availableCash: 450 } });
    const cost = Number(buy.price) * Number(buy.quantity) + Number(buy.fee);
    expect(cost).toBeLessThanOrEqual(50);
    expect(cost).toBeCloseTo(50, 9);
    expect(simulatePaperFill({ ...enter, exposure: { positions: 2, cost: 600, availableCash: 400 } }))
      .toEqual({ fills: [], rejection: 'exposure_limit' });
    expect(simulatePaperFill({ ...enter, exposure: { positions: 3, cost: 550, availableCash: 450 } }))
      .toEqual({ fills: [], rejection: 'position_limit' });
  });

  it('uses the open on a gap through the stop even if an EMA exit is due', () => {
    const position = { price: '100.05', quantity: '1', fee: '0.10005', stop_price: '98.049' };
    const result = simulatePaperFill({ ...enter, position, action: 'close_long', candle: candle(96) });
    expect(result.rejection).toBe('position_stopped');
    expect(result.fills).toHaveLength(1);
    expect(result.fills[0]).toMatchObject({ side: 'sell', execution_reason: 'stop_loss' });
    expect(result.fills[0].price).toBeCloseTo(96 * 0.9995);
  });

  it('checks the persisted stop on a later candle even when there is no signal', () => {
    const { fills: [position] } = simulatePaperFill(enter);
    const result = simulatePaperFill({ ...enter, position, action: null, candle: candle(101, 98) });
    expect(result.fills[0]).toMatchObject({ side: 'sell', execution_reason: 'stop_loss' });
    expect(result.fills[0].price).toBeCloseTo(Number(position.stop_price) * 0.9995);
  });

  it('exits at the open for a close signal above the stop and handles legacy positions', () => {
    const position = { price: 100, quantity: 1, fee: 0.1, stop_price: null };
    const result = simulatePaperFill({ ...enter, position, action: 'close_long', candle: candle(110, 90) });
    expect(result.fills[0]).toMatchObject({ side: 'sell', execution_reason: 'signal', stop_price: 98 });
    expect(result.fills[0].price).toBeCloseTo(109.945);
    expect(result.fills[0].realized_pnl).toBeCloseTo(9.735055);
  });

  it('keeps one long per market and rejects an exit without a position', () => {
    const { fills: [position] } = simulatePaperFill(enter);
    expect(simulatePaperFill({ ...enter, position })).toEqual({ fills: [], rejection: 'position_already_open' });
    expect(simulatePaperFill({ ...enter, action: 'close_long' })).toEqual({ fills: [], rejection: 'no_open_position' });
  });

  const entryBlocks = ['manual_pause', 'daily_loss_limit', 'drawdown_limit'] as const;

  it.each(entryBlocks)('rejects new entries with %s', (reason) => {
    const result = simulatePaperFill({ ...enter, entryRiskRejection: reason, exposure: null });
    expect(result).toEqual({ fills: [], rejection: reason });
  });

  it.each(entryBlocks)('keeps exits active with %s', (reason) => {
    const { fills: [position] } = simulatePaperFill(enter);
    const halted = { ...enter, position, entryRiskRejection: reason };
    expect(simulatePaperFill({ ...halted, action: 'close_long', candle: candle(105) }).fills[0])
      .toMatchObject({ side: 'sell', execution_reason: 'signal' });
    expect(simulatePaperFill({ ...halted, action: null, candle: candle(95) }).fills[0])
      .toMatchObject({ side: 'sell', execution_reason: 'stop_loss' });
  });

  it('scales position size, exposure cap, and max positions under the aggressive profile', () => {
    const aggressive = createPaperFillSimulator('aggressive');
    const conservativeFill = simulatePaperFill(enter).fills[0];
    const aggressiveFill = aggressive(enter).fills[0];
    expect(Number(aggressiveFill.quantity)).toBeGreaterThan(Number(conservativeFill.quantity));

    const atConservativeCap = { ...enter, exposure: { positions: 3, cost: 600, availableCash: 400 } };
    expect(simulatePaperFill(atConservativeCap).rejection).toBe('position_limit');
    expect(aggressive(atConservativeCap).fills).toHaveLength(1);
    expect(aggressive({ ...enter, exposure: { positions: 4, cost: 900, availableCash: 100 } }).rejection)
      .toBe('exposure_limit');
  });

  it('never sizes a spot entry above available cash after realized losses', () => {
    const aggressive = createPaperFillSimulator('aggressive');
    const exposure = { positions: 2, cost: 630, availableCash: 35 };
    const { fills: [buy] } = aggressive({ ...enter, exposure });
    const cost = Number(buy.price) * Number(buy.quantity) + Number(buy.fee);
    expect(cost).toBeLessThanOrEqual(35);
    expect(cost).toBeCloseTo(35, 9);
    expect(aggressive({ ...enter, exposure: { ...exposure, availableCash: 0 } }))
      .toEqual({ fills: [], rejection: 'insufficient_cash' });
  });

  it('keeps both stored and legacy stops when switching to aggressive', () => {
    const aggressive = createPaperFillSimulator('aggressive');
    const { fills: [position] } = simulatePaperFill(enter);
    const input = { ...enter, position, action: null, candle: candle(101, 98) };
    expect(aggressive(input).fills[0]).toMatchObject({ execution_reason: 'stop_loss', stop_price: position.stop_price });
    expect(aggressive({ ...input, position: { ...position, stop_price: null } }).fills[0])
      .toMatchObject({ execution_reason: 'stop_loss', stop_price: position.stop_price });
  });

  it('sizes by the ATR distance from the fill and preserves the stop at exit', () => {
    const { fills: [entry] } = simulatePaperFill({ ...enter, candle: candle(110), stopDistance: 4 });
    expect(entry.stop_price).toBe(106.055);
    expect(entry.quantity).toBeLessThan(simulatePaperFill({ ...enter, candle: candle(110) }).fills[0].quantity);
    const { fills: [exit] } = simulatePaperFill({ ...enter, action: null, position: entry, candle: candle(100), stopDistance: 80 });
    expect(exit.stop_price).toBe(entry.stop_price);
    expect(exit.price).toBe(99.95);
    expect(simulatePaperFill({ ...enter, stopDistance: 300 }).rejection).toBe('invalid_stop_distance');
  });
});
