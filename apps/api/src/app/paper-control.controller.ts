import { createHash, timingSafeEqual } from 'node:crypto';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { getRiskProfileSpec, RISK_PROFILES } from '@crypto-analyzer/core';
import { PaperEntryControlRepository, TradingRiskProfileRepository, type TradingRiskProfileStatus } from '@crypto-analyzer/data-access';
import {
  BadRequestException, Body, Controller, ForbiddenException, Get, Header, Headers, Inject, Put, Query,
  ServiceUnavailableException,
} from '@nestjs/common';
import { z } from 'zod';
import { parsePaperLimit } from './paper-list-query';

const pauseRequest = z.strictObject({ paused: z.boolean(), reason: z.string().trim().min(1).max(255).optional() });
const profileRequest = z.strictObject({
  profile: z.enum(RISK_PROFILES),
  reason: z.string().trim().min(1).max(255).optional(),
});

@Controller('paper/control')
export class PaperControlController {
  constructor(
    private readonly control: PaperEntryControlRepository,
    private readonly riskProfiles: TradingRiskProfileRepository,
    @Inject(APP_ENV) private readonly env: Pick<AppEnv,
      'PAPER_CONTROL_TOKEN' | 'TRADING_RISK_PROFILE' | 'PAPER_MAX_DRAWDOWN_PCT' | 'TRADING_MODE'>,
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

  @Get('profile')
  @Header('Cache-Control', 'no-store')
  async profileStatus() {
    return this.profileResponse(await this.riskProfiles.status(this.env.TRADING_RISK_PROFILE));
  }

  @Put('profile')
  async setProfile(@Headers('authorization') authorization: string | undefined, @Body() body: unknown) {
    this.authorize(authorization);
    if (this.env.TRADING_MODE !== 'paper') {
      throw new ForbiddenException('Risk profile switching requires paper mode');
    }
    const parsed = profileRequest.safeParse(body);
    if (!parsed.success) throw new BadRequestException(parsed.error.issues);
    const current = await this.riskProfiles.setProfile(
      parsed.data.profile, parsed.data.reason ?? null, this.env.TRADING_RISK_PROFILE,
    );
    return this.profileResponse(current);
  }

  @Get('profile/history')
  @Header('Cache-Control', 'no-store')
  async profileHistory(@Headers('authorization') authorization: string | undefined, @Query() query: unknown) {
    this.authorize(authorization);
    return { history: await this.riskProfiles.history(parsePaperLimit(query)) };
  }

  private profileResponse(current: TradingRiskProfileStatus) {
    const drawdown = this.env.PAPER_MAX_DRAWDOWN_PCT;
    return {
      ...current,
      spec: getRiskProfileSpec(current.profile, drawdown),
      availableProfiles: RISK_PROFILES.map((id) => getRiskProfileSpec(id, drawdown)),
    };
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
