import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { PaperPortfolioHistory } from './paper-portfolio-history';

const time = Date.UTC(2026, 11, 10, 12, 30);
const points = [
  { eventId: '1', observedAt: time, equity: 999, drawdownPct: 0.1 },
  { eventId: '2', observedAt: time + 60_000, equity: 990, drawdownPct: 1 },
];

async function setup(portfolios: { quote: string }[] = [{ quote: 'USDT' }]) {
  await TestBed.configureTestingModule({
    imports: [PaperPortfolioHistory],
    providers: [provideHttpClient(), provideHttpClientTesting()],
  }).compileComponents();
  const fixture = TestBed.createComponent(PaperPortfolioHistory);
  fixture.componentRef.setInput('portfolios', portfolios);
  await fixture.whenStable();
  return {
    fixture,
    http: TestBed.inject(HttpTestingController),
    element: fixture.nativeElement as HTMLElement,
  };
}

function control<T extends HTMLElement>(
  element: HTMLElement,
  selector: string,
): T {
  const found = element.querySelector<T>(selector);
  if (!found) throw new Error(`Expected ${selector}`);
  return found;
}

async function choose(
  fixture: ComponentFixture<unknown>,
  select: HTMLSelectElement,
  value: string,
) {
  select.value = value;
  select.dispatchEvent(new Event('change'));
  await fixture.whenStable();
}

async function type(
  fixture: ComponentFixture<unknown>,
  input: HTMLInputElement,
  value: string,
) {
  input.value = value;
  input.dispatchEvent(new Event('change'));
  await fixture.whenStable();
}

it('inspects a valuation and fetches a separate history when the currency changes', async () => {
  const { fixture, http, element } = await setup([
    { quote: 'USDT' },
    { quote: 'USDC' },
  ]);
  http.expectOne('/api/paper/portfolios/USDT/history').flush({ points });
  await fixture.whenStable();

  const slider = control<HTMLInputElement>(element, 'input[type=range]');
  const picker = control<HTMLSelectElement>(element, '#paper-history-quote');
  expect(slider.valueAsNumber).toBe(1);
  slider.valueAsNumber = 0;
  slider.dispatchEvent(new Event('input'));
  await fixture.whenStable();
  expect(slider.getAttribute('aria-valuetext')).toBe('2026-12-10 12:30 UTC');

  await choose(fixture, picker, 'USDC');
  http.expectOne('/api/paper/portfolios/USDC/history').flush({ points: [] });
  await fixture.whenStable();
  expect(element.textContent).toContain('No saved valuations for USDC yet.');
  http.verify();
});

it('requests a preset window and offers a matching CSV export', async () => {
  const { fixture, http, element } = await setup();
  http.expectOne('/api/paper/portfolios/USDT/history').flush({ points });
  await fixture.whenStable();
  expect(
    control<HTMLAnchorElement>(element, 'a.export').getAttribute('href'),
  ).toBe('/api/paper/portfolios/USDT/history/export?format=csv');

  const before = Date.now();
  await choose(
    fixture,
    control<HTMLSelectElement>(element, '#paper-history-period'),
    '24h',
  );
  const request = http.expectOne((req) =>
    req.url.startsWith('/api/paper/portfolios/USDT/history?'),
  );
  const from = Number(
    new URL(request.request.url, 'http://x').searchParams.get('from'),
  );
  expect(request.request.url).toContain('limit=1000');
  expect(from).toBeGreaterThanOrEqual(before - 24 * 3_600_000);
  expect(from).toBeLessThanOrEqual(Date.now() - 24 * 3_600_000);
  request.flush({ points: [] });
  await fixture.whenStable();

  expect(element.textContent).toContain(
    'No saved valuations for USDT in this period.',
  );
  expect(
    control<HTMLAnchorElement>(element, 'a.export').getAttribute('href'),
  ).toBe(`/api/paper/portfolios/USDT/history/export?format=csv&from=${from}`);
  http.verify();
});

it('turns custom UTC dates into an inclusive range', async () => {
  const { fixture, http, element } = await setup();
  http.expectOne('/api/paper/portfolios/USDT/history').flush({ points });
  await choose(
    fixture,
    control<HTMLSelectElement>(element, '#paper-history-period'),
    'custom',
  );
  expect(
    control<HTMLAnchorElement>(element, 'a.export').getAttribute('href'),
  ).toBe('/api/paper/portfolios/USDT/history/export?format=csv');
  http.expectOne('/api/paper/portfolios/USDT/history').flush({ points }); // custom without dates is still unbounded
  await fixture.whenStable();

  await type(
    fixture,
    control<HTMLInputElement>(element, '#paper-history-from'),
    '2026-12-09',
  );
  http
    .expectOne(
      '/api/paper/portfolios/USDT/history?from=1796774400000&limit=1000',
    )
    .flush({ points });
  await type(
    fixture,
    control<HTMLInputElement>(element, '#paper-history-to'),
    '2026-12-10',
  );
  const bounded = http.expectOne(
    '/api/paper/portfolios/USDT/history?from=1796774400000&to=1796947200000&limit=1000',
  );
  bounded.flush({ points });
  await fixture.whenStable();

  // the end date is included: `to` is the following UTC midnight
  expect(Date.UTC(2026, 11, 11)).toBe(1796947200000);
  expect(
    control<HTMLAnchorElement>(element, 'a.export').getAttribute('href'),
  ).toBe(
    '/api/paper/portfolios/USDT/history/export?format=csv&from=1796774400000&to=1796947200000',
  );
  http.verify();
});

it('does not request anything while the custom range is inverted', async () => {
  const { fixture, http, element } = await setup();
  http.expectOne('/api/paper/portfolios/USDT/history').flush({ points });
  await choose(
    fixture,
    control<HTMLSelectElement>(element, '#paper-history-period'),
    'custom',
  );
  http.expectOne('/api/paper/portfolios/USDT/history').flush({ points });
  await fixture.whenStable();

  await type(
    fixture,
    control<HTMLInputElement>(element, '#paper-history-from'),
    '2026-12-10',
  );
  http.expectOne((req) => req.url.includes('from=')).flush({ points });
  await type(
    fixture,
    control<HTMLInputElement>(element, '#paper-history-to'),
    '2026-12-01',
  );
  await fixture.whenStable();

  http.expectNone((req) => req.url.includes('to='));
  expect(element.textContent).toContain(
    'The start date must not be after the end date.',
  );
  expect(element.querySelector('a.export')).toBeNull();
  http.verify();
});
