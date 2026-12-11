import { BadRequestException, Controller, Get, Inject, Query } from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { aggregateCandles, TIMEFRAMES, timeframeToMs, type Candle } from '@crypto-analyzer/core';
import { CandleRepository, SymbolRepository } from '@crypto-analyzer/data-access';
import { z } from 'zod';

/** Same ceiling as a backtest, so the chart can always show a whole run. */
export const MAX_CHART_CANDLES = 20_000;

const utcMs = z.coerce.number().int().min(0).max(8_640_000_000_000_000);

const query = z
  .strictObject({
    exchange: z.string().trim().min(1).max(32).optional(),
    symbol: z.string().trim().min(1).max(32),
    timeframe: z.enum(TIMEFRAMES),
    /** Build the requested timeframe from stored 1m candles (like a backtest with aggregateFrom). */
    aggregateFrom: z.literal('1m').optional(),
    from: utcMs,
    to: utcMs,
  })
  .refine(({ from, to }) => from < to, { path: ['from'], message: '`from` must be earlier than `to`' })
  .refine(({ from, to, timeframe }) => to - from <= MAX_CHART_CANDLES * timeframeToMs(timeframe), {
    path: ['to'],
    message: `The period must span at most ${MAX_CHART_CANDLES} candles`,
  })
  .refine(({ aggregateFrom, timeframe }) => !aggregateFrom || timeframe !== aggregateFrom, {
    path: ['timeframe'],
    message: 'The target timeframe must be larger than 1m',
  });

@Controller('candles')
export class CandlesController {
  constructor(
    private readonly symbols: SymbolRepository,
    private readonly candles: CandleRepository,
    @Inject(APP_ENV) private readonly env: Pick<AppEnv, 'EXCHANGE'>,
  ) {}

  /** GET /api/candles?symbol=BTC/USDT&timeframe=1h&from=<utc ms>&to=<utc ms>[&exchange=okx][&aggregateFrom=1m] */
  @Get()
  async list(@Query() raw: unknown): Promise<{ candles: Candle[] }> {
    const parsed = query.safeParse(raw);
    if (!parsed.success) throw new BadRequestException(parsed.error.issues);
    const { exchange = this.env.EXCHANGE, symbol, timeframe, aggregateFrom, from, to } = parsed.data;

    const symbolId = await this.symbols.findId(exchange, symbol);
    if (symbolId === undefined) return { candles: [] };
    if (aggregateFrom) {
      const source = this.candles.streamRange(symbolId, aggregateFrom, from, to);
      return { candles: await aggregateCandles(source, aggregateFrom, timeframe) };
    }
    return { candles: await this.candles.range(symbolId, timeframe, from, to) };
  }
}
