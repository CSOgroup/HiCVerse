import { Component, inject } from '@angular/core';
import { Router, RouterLink } from '@angular/router';

/** Shown for any URL no route matches. Without it a mistyped or stale link rendered an empty page
 *  under the header (the router only logged NG04002 to the console). */
@Component({
  selector: 'app-not-found',
  standalone: true,
  imports: [RouterLink],
  template: `
    <section class="nf">
      <h1>Page not found</h1>
      <p>There is no page at <code>{{ path }}</code>. It may have moved, or the link may be mistyped.</p>
      <p class="links">
        <a routerLink="/">Home</a>
        <a routerLink="/collection">Collection</a>
        <a routerLink="/visualize">Visualize</a>
        <a routerLink="/query-export">Query &amp; Export</a>
      </p>
    </section>
  `,
  styles: [`
    .nf { max-width: 640px; margin: 80px auto; padding: 0 16px; color: var(--text-1); }
    h1 { font-size: 1.6rem; margin-bottom: 0.6rem; }
    p { color: var(--text-2); line-height: 1.5; }
    code { word-break: break-all; }
    .links { display: flex; flex-wrap: wrap; gap: 16px; margin-top: 1.4rem; }
  `],
})
export class NotFound {
  readonly path = inject(Router).url;
}
