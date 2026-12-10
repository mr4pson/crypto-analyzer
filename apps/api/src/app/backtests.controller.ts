import {
  BadRequestException,
  Controller,
  Get,
  NotFoundException,
  Param,
  ParseUUIDPipe,
  Query,
} from '@nestjs/common';
import type { BacktestRunPage } from '@crypto-analyzer/core';
import { BacktestRunRepository } from '@crypto-analyzer/data-access';
import { z } from 'zod';

const pageQuery = z.strictObject({
  limit: z.coerce.number().int().min(1).max(100).default(20),
  before: z.uuidv4().optional(),
});

@Controller('backtests')
export class BacktestsController {
  constructor(private readonly runs: BacktestRunRepository) {}

  @Get()
  async list(@Query() query: unknown): Promise<BacktestRunPage> {
    const parsed = pageQuery.safeParse(query);
    if (!parsed.success) throw new BadRequestException(parsed.error.issues);
    const { limit, before } = parsed.data;
    const entries = await this.runs.list(limit + 1, before);
    if (!entries) throw new NotFoundException('Backtest page cursor was not found');
    const runs = entries.slice(0, limit);
    return {
      runs,
      nextBefore: entries.length > limit ? runs[limit - 1].runId : null,
    };
  }

  @Get(':runId')
  async get(@Param('runId', new ParseUUIDPipe({ version: '4' })) runId: string) {
    const run = await this.runs.findView(runId);
    if (!run) throw new NotFoundException(`Backtest run ${runId} was not found`);
    return run;
  }
}
