import {
  BadRequestException,
  Body,
  Controller,
  Get,
  HttpCode,
  HttpStatus,
  Inject,
  Param,
  ParseUUIDPipe,
  Post,
} from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { getRiskProfileSpec, PAPER_REFERENCE_CAPITAL, PAPER_SPOT_FEES, RISK_PROFILES, SPOT_EXECUTION_VERSION, TIMEFRAMES, timeframeToMs } from '@crypto-analyzer/core';
import { TradingRiskProfileRepository } from '@crypto-analyzer/data-access';
import { z } from 'zod';
import { BacktestService } from './backtest.service';

const MAX_CANDLES = 20_000;
const name = z.string().trim().min(1).max(32);
const utcTimestamp = z.iso.datetime().transform((value) => Date.parse(value));
const cost = z.number().min(0).lt(1);
const period = z.number().int().positive().max(2_000);
const sidewaysFilter = z.union([
  z.boolean(),
  z.strictObject({
    lookbackBars: z.number().int().positive().max(MAX_CANDLES - 2),
    maxDrift: z.number().nonnegative(),
    maxEfficiency: z.number().min(0).max(1),
  }),
]);
const emaStrategy = z
  .strictObject({
    id: z.literal('ema-cross'),
    fast: period,
    slow: period,
    marketRegimeFilter: z.boolean().optional(),
    atrStop: z.boolean().optional(),
  })
  .refine(({ fast, slow }) => fast < slow, {
    path: ['fast'],
    message: 'fast must be less than slow',
  });

const body = z
  .strictObject({
    exchange: name.optional(),
    symbol: name,
    timeframe: z.enum(TIMEFRAMES),
    riskProfile: z.enum(RISK_PROFILES).optional(),
    aggregateFrom: z.literal('1m').optional(),
    from: utcTimestamp,
    to: utcTimestamp,
    strategy: z.discriminatedUnion('id', [
      emaStrategy,
      z.strictObject({ id: z.literal('mean-reversion'), sidewaysFilter: sidewaysFilter.optional() }),
    ])
      .default({ id: 'ema-cross', fast: 12, slow: 26 }),
    initialCash: z
      .number()
      .positive()
      .max(Number.MAX_SAFE_INTEGER)
      .default(PAPER_REFERENCE_CAPITAL),
    positionFraction: z.number().positive().max(1).default(1),
    warmupCandles: z.number().int().min(0).lt(MAX_CANDLES).optional(),
    fees: z.strictObject({
      makerFee: cost.default(0),
      takerFee: cost,
      slippage: cost,
    }).default(PAPER_SPOT_FEES),
  })
  .refine(({ from, to }) => to > from, {
    path: ['to'],
    message: 'to must be after from',
  })
  .refine(
    ({ from, to, timeframe }) =>
      to - from <= MAX_CANDLES * timeframeToMs(timeframe),
    {
      path: ['to'],
      message: `The period must span at most ${MAX_CANDLES} candles`,
    },
  )
  .superRefine(({ aggregateFrom, timeframe, from, to }, ctx) => {
    if (!aggregateFrom) return;
    const step = timeframeToMs(timeframe);
    if (timeframe === aggregateFrom) {
      ctx.addIssue({
        code: 'custom',
        path: ['timeframe'],
        message: 'The target timeframe must be larger than 1m',
      });
    }
    if (from % step !== 0 || to % step !== 0) {
      ctx.addIssue({
        code: 'custom',
        path: ['from'],
        message: 'from and to must match UTC target timeframe boundaries',
      });
    }
  });

@Controller('backtest')
export class BacktestController {
  constructor(
    private readonly backtest: BacktestService,
    private readonly riskProfiles: TradingRiskProfileRepository,
    @Inject(APP_ENV) private readonly env: AppEnv,
  ) {}

  @Post()
  @HttpCode(HttpStatus.ACCEPTED)
  async enqueue(@Body() raw: unknown) {
    const { success, data, error } = body.safeParse(raw);
    if (!success) throw new BadRequestException(error.issues);
    const { riskProfile, ...request } = data;
    const profile = riskProfile ?? (await this.riskProfiles.status(this.env.TRADING_RISK_PROFILE)).profile;
    return this.backtest.enqueue({
      ...request,
      exchange: data.exchange ?? this.env.EXCHANGE,
      execution: {
        version: SPOT_EXECUTION_VERSION,
        profile: getRiskProfileSpec(profile, this.env.PAPER_MAX_DRAWDOWN_PCT),
      },
    });
  }

  @Get(':runId')
  get(@Param('runId', new ParseUUIDPipe({ version: '4' })) runId: string) {
    return this.backtest.get(runId);
  }
}
