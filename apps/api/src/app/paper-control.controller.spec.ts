import type { PaperEntryControlRepository, TradingRiskProfileRepository } from '@crypto-analyzer/data-access';
import { BadRequestException, ForbiddenException, ServiceUnavailableException } from '@nestjs/common';
import { PaperControlController } from './paper-control.controller';

const token = 'test-control-token';
const request = { paused: true };

function setup(configuredToken = token, tradingMode: 'paper' | 'live' = 'paper') {
  const repository = { setPaused: vi.fn(), history: vi.fn(), status: vi.fn() };
  const riskProfiles = {
    status: vi.fn().mockResolvedValue({ profile: 'conservative', changedAt: null }),
    setProfile: vi.fn((profile: string) => Promise.resolve({ profile, changedAt: 1 })),
    history: vi.fn(),
  };
  const controller = new PaperControlController(
    repository as unknown as PaperEntryControlRepository,
    riskProfiles as unknown as TradingRiskProfileRepository,
    { PAPER_CONTROL_TOKEN: configuredToken, TRADING_RISK_PROFILE: 'conservative',
      PAPER_MAX_DRAWDOWN_PCT: 4.25, TRADING_MODE: tradingMode },
  );
  return { controller, repository, riskProfiles };
}

describe('PaperControlController', () => {
  it('allows a status read when mutation is disabled', async () => {
    const { controller, repository } = setup('');
    await controller.status();
    expect(repository.status).toHaveBeenCalledOnce();
    await expect(controller.setPaused(`Bearer ${token}`, request)).rejects.toBeInstanceOf(ServiceUnavailableException);
    expect(repository.setPaused).not.toHaveBeenCalled();
  });

  it('requires the bearer token for mutation and audit notes', async () => {
    const { controller, repository } = setup();
    await expect(controller.setPaused('Bearer incorrect', request)).rejects.toBeInstanceOf(ForbiddenException);
    await expect(controller.history(undefined, {})).rejects.toBeInstanceOf(ForbiddenException);
    expect(repository.setPaused).not.toHaveBeenCalled();
    expect(repository.history).not.toHaveBeenCalled();
  });

  it('validates pause requests and leaves the reason optional', async () => {
    const { controller, repository } = setup();
    const bearer = `Bearer ${token}`;
    await expect(controller.setPaused(bearer, { paused: 'false' })).rejects.toBeInstanceOf(BadRequestException);
    await controller.setPaused(bearer, { paused: true, reason: '  Review positions  ' });
    await controller.setPaused(bearer, { paused: false });
    expect(repository.setPaused.mock.calls).toEqual([[true, 'Review positions'], [false, null]]);
  });

  it('reads and switches the trading risk profile with token protection', async () => {
    const { controller, riskProfiles } = setup();
    const status = await controller.profileStatus();
    expect(status.profile).toBe('conservative');
    expect(status.availableProfiles.map((p) => p.id)).toEqual(['conservative', 'aggressive']);
    expect(status.spec.maxDrawdownPct).toBe(4.25);
    expect(status.availableProfiles.map((p) => p.maxDrawdownPct)).toEqual([4.25, 15]);

    await expect(controller.setProfile(undefined, { profile: 'aggressive' })).rejects.toBeInstanceOf(ForbiddenException);
    await expect(controller.setProfile(`Bearer ${token}`, { profile: 'yolo' })).rejects.toBeInstanceOf(BadRequestException);

    const aggressive = await controller.setProfile(`Bearer ${token}`, { profile: 'aggressive', reason: '  Compare profiles  ' });
    const conservative = await controller.setProfile(`Bearer ${token}`, { profile: 'conservative' });
    expect(aggressive.spec.maxDrawdownPct).toBe(15);
    expect(conservative.spec.maxDrawdownPct).toBe(4.25);
    expect(riskProfiles.setProfile.mock.calls).toEqual([
      ['aggressive', 'Compare profiles', 'conservative'], ['conservative', null, 'conservative'],
    ]);
  });

  it('does not allow the paper profile endpoint to change settings in live mode', async () => {
    const { controller, riskProfiles } = setup(token, 'live');
    await expect(controller.setProfile(`Bearer ${token}`, { profile: 'aggressive' })).rejects.toBeInstanceOf(ForbiddenException);
    expect(riskProfiles.setProfile).not.toHaveBeenCalled();
  });
});
