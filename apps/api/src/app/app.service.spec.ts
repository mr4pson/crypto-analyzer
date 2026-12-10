import { AppService } from './app.service';

describe('AppService', () => {
  it('reports health', () => {
    expect(new AppService().getHealth().status).toBe('ok');
  });
});
