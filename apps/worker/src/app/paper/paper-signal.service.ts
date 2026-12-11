import { Inject, Injectable } from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { timeframeToMs, type CandleClosedEvent } from '@crypto-analyzer/core';
import {
  CandleRepository,
  PaperSignalRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import { EmaCrossStrategy } from '@crypto-analyzer/strategy';

const FAST_EMA = 12;
const SLOW_EMA = 26;

@Injectable()
export class PaperSignalService {
  constructor(
    private readonly symbols: SymbolRepository,
    private readonly candles: CandleRepository,
    private readonly signals: PaperSignalRepository,
    @Inject(APP_ENV) private readonly env: Pick<AppEnv, 'PAPER_MARKET_REGIME_FILTER' | 'PAPER_ATR_STOP'>,
  ) {}

  async evaluate(
    eventId: string,
    { exchange, symbol, timeframe, candle }: CandleClosedEvent,
  ): Promise<void> {
    if (await this.signals.hasEvaluated(eventId)) return;
    const symbolId = await this.symbols.findId(exchange, symbol);
    if (symbolId === undefined) return;

    const step = timeframeToMs(timeframe);
    const { openTime } = candle;
    const strategy = new EmaCrossStrategy({
      timeframe, fast: FAST_EMA, slow: SLOW_EMA,
      marketRegimeFilter: this.env.PAPER_MARKET_REGIME_FILTER,
      atrStop: this.env.PAPER_ATR_STOP,
    });
    const history = await this.candles.range(
      symbolId,
      timeframe,
      openTime - (strategy.historyLength - 1) * step,
      openTime,
    );
    let start = history.length;
    let expectedOpenTime = openTime - step;
    while (start > 0 && history[start - 1].openTime === expectedOpenTime) {
      start--;
      expectedOpenTime -= step;
    }

    const { signal, reason } = strategy.evaluateDecision([...history.slice(start), candle], symbol);
    await this.signals.save({
      event_id: eventId,
      symbol_id: symbolId,
      timeframe,
      open_time: openTime,
      evaluated_at: Date.now(),
      action: signal?.action ?? null,
      stop_distance: signal?.stopDistance ?? null,
      reason,
    });
  }
}
