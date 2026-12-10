import { Component, signal } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Toolbar } from 'primeng/toolbar';
import { Button } from 'primeng/button';

@Component({
  imports: [RouterOutlet, RouterLink, RouterLinkActive, Toolbar, Button],
  selector: 'app-root',
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App {
  protected readonly dark = signal(true);

  constructor() {
    this.apply();
  }

  protected toggleTheme(): void {
    this.dark.update((v) => !v);
    this.apply();
  }

  private apply(): void {
    document.documentElement.classList.toggle('app-dark', this.dark());
  }
}
