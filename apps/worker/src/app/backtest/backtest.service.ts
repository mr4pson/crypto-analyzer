import {
  Injectable,
  NotFoundException,
  UnprocessableEntityException,
} from '@nestjs/common';
import { runBacktest, type BacktestConfig } from '@crypto-analyzer/backtest';
import { aggregateCandles, timeframeToMs } from '@crypto-analyzer/core';
import {
  BacktestRunRepository,
  CandleRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import { EmaCrossStrategy, MeanReversionStrategy, type EmaCrossParams, type MeanReversionParams } from '@crypto-analyzer/strategy';

export interface BacktestRequest extends BacktestConfig {
  exchange: string;
  from: number;
  to: number;
  aggregateFrom?: '1m';
  strategy: ({ id: 'ema-cross' } & Omit<EmaCrossParams, 'timeframe'>)
    | ({ id: 'mean-reversion' } & Omit<MeanReversionParams, 'timeframe'>);
}

@Injectable()
export class BacktestService {
  constructor(
    private readonly symbols: SymbolRepository,
    private readonly candles: CandleRepository,
    private readonly runs: BacktestRunRepository,
  ) {}

  async enqueue(request: BacktestRequest) {
    const { exchange, symbol } = request;
    const symbolId = await this.symbols.findId(exchange, symbol);
    if (symbolId === undefined) {
      throw new NotFoundException(`No candle history for ${exchange} ${symbol}`);
    }
    return this.runs.create(symbolId, request);
  }

  async process(runId: string): Promise<void> {
    const run = await this.runs.findById<BacktestRequest>(runId);
    if (!run || run.status === 'completed' || run.status === 'failed') return;
    if (!run.request) throw new Error('Backtest request is missing');

    await this.runs.markRunning(runId);
    try {
      const record = await this.calculate(run.symbolId, run.request);
      await this.runs.complete(runId, record);
    } catch (error) {
      if (!(error instanceof UnprocessableEntityException)) throw error;
      await this.runs.fail(runId, error.message);
    }
  }

  private async calculate(symbolId: number, request: BacktestRequest) {
    const { timeframe, from, to, strategy, aggregateFrom } = request;
    const candles = aggregateFrom
      ? await aggregateCandles(
          this.candles.streamRange(symbolId, aggregateFrom, from, to),
          aggregateFrom,
          timeframe,
        )
      : await this.candles.range(symbolId, timeframe, from, to);
    const step = timeframeToMs(timeframe);
    if (aggregateFrom && candles.length !== (to - from) / step) {
      throw new UnprocessableEntityException(
        'Minute candle history is incomplete for the requested aggregation period',
      );
    }
    const first = candles[0];
    const last = candles[candles.length - 1];
    const model = strategy.id === 'mean-reversion'
      ? new MeanReversionStrategy({ timeframe, sidewaysFilter: strategy.sidewaysFilter })
      : new EmaCrossStrategy({
          timeframe, fast: strategy.fast, slow: strategy.slow,
          marketRegimeFilter: strategy.marketRegimeFilter, atrStop: strategy.atrStop,
        });
    if (!first || !last || candles.length <= model.minimumEntryHistory) {
      throw new UnprocessableEntityException(
        `At least ${model.minimumEntryHistory + 1} candles are required for this strategy`,
      );
    }
    if (candles.length <= (request.warmupCandles ?? 0)) {
      throw new UnprocessableEntityException('The candle range must extend past the requested warm-up');
    }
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

    const result = runBacktest(request.execution ? {
      id: model.id,
      params: model.params,
      onCandle: (context) => model.evaluateCandles(context.candles(timeframe, model.historyLength), context.symbol),
    } : model, candles, request);
    return {
      parameters: request,
      candleCount: candles.length,
      firstOpenTime: first.openTime,
      lastOpenTime: last.openTime,
      ...result,
    };
  }

  async get(runId: string) {
    const run = await this.runs.findView(runId);
    if (!run) throw new NotFoundException(`Backtest run ${runId} was not found`);
    return run;
  }
}
