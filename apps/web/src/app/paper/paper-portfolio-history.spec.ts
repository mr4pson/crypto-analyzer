import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { PaperPortfolioHistory } from './paper-portfolio-history';

it('inspects a valuation and fetches a separate history when the currency changes', async () => {
  await TestBed.configureTestingModule({
    imports: [PaperPortfolioHistory],
    providers: [provideHttpClient(), provideHttpClientTesting()],
  }).compileComponents();
  const fixture = TestBed.createComponent(PaperPortfolioHistory);
  fixture.componentRef.setInput('portfolios', [{ quote: 'USDT' }, { quote: 'USDC' }]);
  await fixture.whenStable();
  const http = TestBed.inject(HttpTestingController);
  const time = Date.UTC(2026, 11, 10, 12, 30);
  http.expectOne('/api/paper/portfolios/USDT/history').flush({ points: [
    { eventId: '1', observedAt: time, equity: 999, drawdownPct: 0.1 },
    { eventId: '2', observedAt: time + 60_000, equity: 990, drawdownPct: 1 },
  ] });
  await fixture.whenStable();

  const element = fixture.nativeElement as HTMLElement;
  const slider = element.querySelector<HTMLInputElement>('input[type=range]');
  const picker = element.querySelector('select');
  if (!picker || !slider) throw new Error('Expected history controls');
  expect(slider.valueAsNumber).toBe(1);
  slider.valueAsNumber = 0;
  slider.dispatchEvent(new Event('input'));
  await fixture.whenStable();
  expect(slider.getAttribute('aria-valuetext')).toBe('2026-12-10 12:30 UTC');

  picker.value = 'USDC';
  picker.dispatchEvent(new Event('change'));
  await fixture.whenStable();
  http.expectOne('/api/paper/portfolios/USDC/history').flush({ points: [] });
  await fixture.whenStable();
  expect(element.textContent).toContain('No saved valuations for USDC yet.');
  http.verify();
});
