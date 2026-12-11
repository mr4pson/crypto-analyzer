import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { RISK_PROFILE_SPECS } from '@crypto-analyzer/core';
import { PaperDashboard } from './paper-dashboard';

const riskProfile = {
  profile: 'conservative', spec: RISK_PROFILE_SPECS.conservative, changedAt: null,
  availableProfiles: Object.values(RISK_PROFILE_SPECS),
};

describe('PaperDashboard', () => {
  let http: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [PaperDashboard],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents();
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('renders a paused portfolio and both fills on the same candle', async () => {
    const fixture = TestBed.createComponent(PaperDashboard);
    const time = Date.UTC(2026, 11, 10, 23, 51);
    http.expectOne('/api/paper/portfolios').flush({ portfolios: [{
      quote: 'USDT', cash: 820.000000004, equity: 940.123456, peakEquity: 1000, marketValue: 120,
      realizedPnl: 15, unrealizedPnl: -75, openPositions: 1, drawdownPct: 6.012345, maxDrawdownPct: 5,
      drawdownLimitReached: true, updatedAt: time,
    }] });
    const market = { eventId: '42', exchange: 'okx', symbol: 'BTC/USDT', timeframe: '1m' };
    const fill = { ...market, filledAt: time, price: 100, quantity: 2, fee: 0.2 };
    http.expectOne('/api/paper/fills').flush({ fills: [
      { ...fill, side: 'sell', realizedPnl: -5, executionReason: 'stop_loss' },
      { ...fill, side: 'buy', realizedPnl: null, executionReason: 'signal' },
    ] });
    http.expectOne('/api/paper/rejections').flush({ rejections: [
      { ...market, openTime: time, action: 'open_long', reason: 'manual_pause' },
    ] });
    http.expectOne('/api/paper/control').flush({ paused: true, changedAt: time });
    http.expectOne('/api/paper/control/profile').flush(riskProfile);
    await fixture.whenStable();
    http.expectOne('/api/paper/portfolios/USDT/history').flush({ points: [
      { eventId: '41', observedAt: time - 60_000, equity: 1000, drawdownPct: 0 },
      { eventId: '42', observedAt: time, equity: 940, drawdownPct: 6 },
    ] });
    await fixture.whenStable();

    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Manual pause active');
    expect(element.querySelector('app-paper-risk-profile')?.textContent).toContain('Conservative');
    expect(element.textContent).toContain('Drawdown limit reached');
    expect(element.querySelector('.equity')?.textContent?.trim()).toBe('940.12');
    expect(element.querySelector('.drawdown-label strong')?.textContent?.trim()).toBe('6.01% / 5%');
    expect(element.querySelectorAll('app-paper-history-chart')).toHaveLength(2);
    expect(element.textContent).toContain('2026-12-10 23:51');
    const rows = element.querySelectorAll('[aria-labelledby="executions-heading"] tbody tr');
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('Stop loss');
    expect(rows[1].textContent).toContain('Buy');
    expect(element.querySelector('[aria-labelledby="rejections-heading"] tbody')?.textContent)
      .toContain('Manual pause');
  });

  it('keeps successful sections visible and retries failures on refresh', async () => {
    const fixture = TestBed.createComponent(PaperDashboard);
    function respond(controlAvailable: boolean): void {
      http.expectOne('/api/paper/portfolios').flush({ portfolios: [] });
      http.expectOne('/api/paper/fills').flush({ fills: [] });
      http.expectOne('/api/paper/rejections').flush({ rejections: [] });
      const control = http.expectOne('/api/paper/control');
      const profile = http.expectOne('/api/paper/control/profile');
      if (controlAvailable) control.flush({ paused: false, changedAt: null });
      else control.flush('Unavailable', { status: 503, statusText: 'Service Unavailable' });
      if (controlAvailable) profile.flush(riskProfile);
      else profile.flush('Unavailable', { status: 503, statusText: 'Service Unavailable' });
    }
    respond(false);
    await fixture.whenStable();

    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Could not load manual pause status.');
    expect(element.textContent).toContain('Could not load trading risk profile.');
    expect(element.textContent).toContain('No paper executions yet.');
    const refresh = element.querySelector<HTMLButtonElement>('button.ui-button');
    if (!refresh) throw new Error('Refresh button was not rendered');
    refresh.click();
    respond(true);
    await fixture.whenStable();
    expect(element.textContent).toContain('Manual pause off');
    expect(element.textContent).not.toContain('Could not load manual pause status.');
  });
});
