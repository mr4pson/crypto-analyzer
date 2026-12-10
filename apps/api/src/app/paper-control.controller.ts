import { createHash, timingSafeEqual } from 'node:crypto';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { PaperEntryControlRepository } from '@crypto-analyzer/data-access';
import {
  BadRequestException, Body, Controller, ForbiddenException, Get, Header, Headers, Inject, Put, Query,
  ServiceUnavailableException,
} from '@nestjs/common';
import { z } from 'zod';
import { parsePaperLimit } from './paper-list-query';

const pauseRequest = z.strictObject({ paused: z.boolean(), reason: z.string().trim().min(1).max(255).optional() });

@Controller('paper/control')
export class PaperControlController {
  constructor(
    private readonly control: PaperEntryControlRepository,
    @Inject(APP_ENV) private readonly env: Pick<AppEnv, 'PAPER_CONTROL_TOKEN'>,
  ) {}

  @Get()
  @Header('Cache-Control', 'no-store')
  async status() {
    return this.control.status();
  }

  @Put()
  async setPaused(@Headers('authorization') authorization: string | undefined, @Body() body: unknown) {
    this.authorize(authorization);
    const parsed = pauseRequest.safeParse(body);
    if (!parsed.success) throw new BadRequestException(parsed.error.issues);
    return this.control.setPaused(parsed.data.paused, parsed.data.reason ?? null);
  }

  @Get('history')
  @Header('Cache-Control', 'no-store')
  async history(@Headers('authorization') authorization: string | undefined, @Query() query: unknown) {
    this.authorize(authorization);
    return { history: await this.control.history(parsePaperLimit(query)) };
  }

  private authorize(authorization: string | undefined): void {
    const expected = this.env.PAPER_CONTROL_TOKEN;
    if (!expected) throw new ServiceUnavailableException('Paper entry control token is not configured');
    const provided = /^Bearer +(\S+)$/i.exec(authorization ?? '')?.[1];
    if (!provided || !timingSafeEqual(
      createHash('sha256').update(provided).digest(),
      createHash('sha256').update(expected).digest(),
    )) {
      throw new ForbiddenException('Valid paper entry control bearer token required');
    }
  }
}
