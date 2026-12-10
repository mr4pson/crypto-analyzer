import {
  BadRequestException,
  Body,
  Controller,
  Get,
  HttpCode,
  Post,
} from '@nestjs/common';
import { TIMEFRAMES } from '@crypto-analyzer/core';
import { z } from 'zod';
import { BackfillService } from './backfill.service';

const body = z.object({
  symbol: z.string().min(3).default('BTC/USDT'),
  timeframe: z.enum(TIMEFRAMES),
  /** How many days of history to ensure. */
  days: z.number().positive().max(3650).default(30),
});

@Controller('backfill')
export class BackfillController {
  constructor(private readonly backfill: BackfillService) {}

  @Get()
  list() {
    return this.backfill.list();
  }

  /** POST /api/backfill  {"symbol":"BTC/USDT","timeframe":"1m","days":30} */
  @Post()
  @HttpCode(202)
  start(@Body() raw: unknown) {
    const parsed = body.safeParse(raw);
    if (!parsed.success) throw new BadRequestException(parsed.error.issues);
    const { symbol, timeframe, days } = parsed.data;
    try {
      return this.backfill.start({
        symbol,
        timeframe,
        from: Date.now() - days * 86_400_000,
      });
    } catch (err) {
      throw new BadRequestException(
        err instanceof Error ? err.message : String(err),
      );
    }
  }
}
