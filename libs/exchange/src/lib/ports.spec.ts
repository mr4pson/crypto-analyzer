import type { ExecutionPort } from './ports';

describe('ports', () => {
  it('ExecutionPort can be implemented by a trivial fake', async () => {
    const fake: ExecutionPort = {
      mode: 'simulated',
      placeOrder: async (req) => ({
        clientOrderId: req.clientOrderId,
        status: 'filled',
        filledQuantity: req.quantity,
      }),
      cancelOrder: async () => undefined,
      getPosition: async () => null,
      getBalance: async () => ({ currency: 'USDT', free: 0, total: 0 }),
    };
    const r = await fake.placeOrder({
      clientOrderId: 'a',
      symbol: 'BTC/USDT',
      side: 'buy',
      type: 'market',
      quantity: 1,
    });
    expect(r.status).toBe('filled');
  });
});
