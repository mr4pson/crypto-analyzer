import {
  Injectable,
  NotFoundException,
  UnprocessableEntityException,
} from '@nestjs/common';
import { runBacktest, type BacktestConfig } from '@crypto-analyzer/backtest';
import { timeframeToMs } from '@crypto-analyzer/core';
import {
  BacktestRunRepository,
  CandleRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import { EmaCrossStrategy } from '@crypto-analyzer/strategy';

export interface BacktestRequest extends BacktestConfig {
  exchange: string;
  from: number;
  to: number;
  strategy: { id: 'ema-cross'; fast: number; slow: number };
}

@Injectable()
export class BacktestService {
  constructor(
    private readonly symbols: SymbolRepository,
    private readonly candles: CandleRepository,
    private readonly runs: BacktestRunRepository,
  ) {}

  async run(request: BacktestRequest) {
    const { exchange, symbol, timeframe, from, to, strategy } = request;
    const symbolId = await this.symbols.findId(exchange, symbol);
    if (symbolId === undefined) {
      throw new NotFoundException(`No candle history for ${exchange} ${symbol}`);
    }

    const candles = await this.candles.range(symbolId, timeframe, from, to);
    const first = candles[0];
    const last = candles[candles.length - 1];
    if (!first || !last || candles.length < strategy.slow + 2) {
      throw new UnprocessableEntityException(
        `At least ${strategy.slow + 2} candles are required for this EMA configuration`,
      );
    }
    const step = timeframeToMs(timeframe);
    const hasGap =
      first.openTime - from >= step ||
      to - last.openTime > step ||
      candles.some(
        (candle, index) =>
          index > 0 && candle.openTime - candles[index - 1].openTime !== step,
      );
    if (hasGap) {
      throw new UnprocessableEntityException(
        'Candle history is incomplete for the requested period',
      );
    }

    const result = runBacktest(
      new EmaCrossStrategy({
        timeframe,
        fast: strategy.fast,
        slow: strategy.slow,
      }),
      candles,
      request,
    );
    const record = {
      parameters: request,
      candleCount: candles.length,
      firstOpenTime: first.openTime,
      lastOpenTime: last.openTime,
      ...result,
    };
    const saved = await this.runs.save(symbolId, record);
    return { ...record, ...saved };
  }

  async get(runId: string) {
    const run = await this.runs.findById(runId);
    if (!run) throw new NotFoundException(`Backtest run ${runId} was not found`);
    return { ...run.result, runId: run.runId, createdAt: run.createdAt };
  }
}
