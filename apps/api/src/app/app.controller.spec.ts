import { Test, TestingModule } from '@nestjs/testing';
import { AppController } from './app.controller';
import { AppService } from './app.service';

describe('AppController', () => {
  let controller: AppController;

  beforeAll(async () => {
    const app: TestingModule = await Test.createTestingModule({
      controllers: [AppController],
      providers: [AppService],
    }).compile();
    controller = app.get(AppController);
  });

  it('returns API info', () => {
    expect(controller.getData()).toEqual({ message: 'Crypto Analyzer API' });
  });

  it('returns health with paper mode by default', () => {
    delete process.env['TRADING_MODE'];
    const h = controller.getHealth();
    expect(h.status).toBe('ok');
    expect(h.tradingMode).toBe('paper');
  });
});
