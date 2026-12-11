import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { RISK_PROFILE_SPECS } from '@crypto-analyzer/core';
import { PaperRiskProfile, type RiskProfileResponse } from './paper-risk-profile';

const initialState: RiskProfileResponse = {
  profile: 'conservative',
  spec: RISK_PROFILE_SPECS.conservative,
  changedAt: null,
  availableProfiles: [RISK_PROFILE_SPECS.conservative, RISK_PROFILE_SPECS.aggressive],
};

describe('PaperRiskProfile', () => {
  it('shows active profile specs and switches to aggressive with a bearer token', async () => {
    await TestBed.configureTestingModule({
      imports: [PaperRiskProfile],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents();

    const fixture = TestBed.createComponent(PaperRiskProfile);
    const switched = vi.fn();
    fixture.componentInstance.switched.subscribe(switched);
    fixture.componentRef.setInput('state', initialState);
    await fixture.whenStable();

    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Conservative');
    expect(el.textContent).toContain('1×');

    const aggressiveBtn = [...el.querySelectorAll('button.option')].find((b) =>
      b.textContent?.includes('Aggressive'),
    ) as HTMLButtonElement;
    aggressiveBtn.click();
    await fixture.whenStable();
    expect(el.textContent).toContain('1×');
    expect(el.textContent).toContain('Aggressive mode allows larger entries');

    const tokenInput = el.querySelector<HTMLInputElement>('input[name=token]');
    const reasonInput = el.querySelector<HTMLInputElement>('input[name=reason]');
    if (!tokenInput || !reasonInput) throw new Error('Expected token and reason inputs');
    tokenInput.value = 'secret-token';
    tokenInput.dispatchEvent(new Event('input'));
    reasonInput.value = 'Compare profiles';
    reasonInput.dispatchEvent(new Event('input'));
    await fixture.whenStable();

    el.querySelector('form')?.dispatchEvent(new Event('submit'));
    const http = TestBed.inject(HttpTestingController);
    const req = http.expectOne('/api/paper/control/profile');
    expect(req.request.method).toBe('PUT');
    expect(req.request.headers.get('Authorization')).toBe('Bearer secret-token');
    expect(req.request.body).toEqual({ profile: 'aggressive', reason: 'Compare profiles' });
    const updated = { ...initialState, profile: 'aggressive', spec: RISK_PROFILE_SPECS.aggressive, changedAt: 1 };
    req.flush(updated);
    await fixture.whenStable();

    expect(switched).toHaveBeenCalledOnce();
    expect(switched).toHaveBeenCalledWith(updated);
    http.verify();
  });
});
