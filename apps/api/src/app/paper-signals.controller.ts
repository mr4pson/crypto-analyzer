import { BadRequestException, Controller, Get, Query } from '@nestjs/common';
import { PaperSignalRepository } from '@crypto-analyzer/data-access';
import { z } from 'zod';

const listQuery = z.strictObject({
  limit: z.coerce.number().int().min(1).max(100).default(20),
});

@Controller('paper/signals')
export class PaperSignalsController {
  constructor(private readonly paperSignals: PaperSignalRepository) {}

  @Get()
  async list(@Query() query: unknown) {
    const parsed = listQuery.safeParse(query);
    if (!parsed.success) throw new BadRequestException(parsed.error.issues);
    return { signals: await this.paperSignals.listSignals(parsed.data.limit) };
  }
}
