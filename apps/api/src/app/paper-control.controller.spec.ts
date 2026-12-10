import type { PaperEntryControlRepository } from '@crypto-analyzer/data-access';
import { BadRequestException, ForbiddenException, ServiceUnavailableException } from '@nestjs/common';
import { PaperControlController } from './paper-control.controller';

const token = 'test-control-token';
const request = { paused: true };

function setup(configuredToken = token) {
  const repository = { setPaused: vi.fn(), history: vi.fn(), status: vi.fn() };
  const controller = new PaperControlController(repository as unknown as PaperEntryControlRepository, {
    PAPER_CONTROL_TOKEN: configuredToken,
  });
  return { controller, repository };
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
});
