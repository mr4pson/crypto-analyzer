import { Route } from '@angular/router';

export const appRoutes: Route[] = [
  {
    path: '',
    pathMatch: 'full',
    loadComponent: () =>
      import('./dashboard/dashboard').then((m) => m.Dashboard),
  },
  {
    path: 'backtests',
    loadComponent: () =>
      import('./backtests/backtest-history').then((m) => m.BacktestHistory),
  },
  {
    path: 'backtests/:runId',
    loadComponent: () =>
      import('./backtests/backtest-detail').then((m) => m.BacktestDetail),
  },
  {
    path: 'paper',
    loadComponent: () => import('./paper/paper-dashboard').then((m) => m.PaperDashboard),
  },
  { path: '**', redirectTo: '' },
];
