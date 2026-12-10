import { AppController } from './app.controller';
import type { AppService } from './app.service';

describe('AppController', () => {
  const service = {
    getData: () => ({ message: 'Crypto Analyzer API' }),
    getHealth: async () => ({
      status: 'ok',
      tradingMode: 'paper',
      database: 'up',
      time: 't',
    }),
  } as unknown as AppService;
  const controller = new AppController(service);

  it('returns API info', () => {
    expect(controller.getData()).toEqual({ message: 'Crypto Analyzer API' });
  });

  it('delegates health to the service', async () => {
    expect(await controller.getHealth()).toMatchObject({
      status: 'ok',
      database: 'up',
    });
  });
});
