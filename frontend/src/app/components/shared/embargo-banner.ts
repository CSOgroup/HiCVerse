import { Component, computed, inject, input } from '@angular/core';
import { EXPORTS_EMBARGO_NOTICE, SiteConfigService } from '../../services/site-config.service';

/**
 * Slim notice shown while downloads (or bulk exports) are held back until publication.
 * Renders nothing when the embargo is off. Not dismissible: it states a policy, and it is
 * one line on desktop, so it costs little.
 *
 *   <app-embargo-banner />                  file downloads (Collection page)
 *   <app-embargo-banner kind="exports" />   bulk exports (chromAPI page)
 */
@Component({
  selector: 'app-embargo-banner',
  standalone: true,
  template: `
    @if (show()) {
      <div class="embargo-banner" role="note">
        <span class="embargo-icon" aria-hidden="true">ⓘ</span>
        <span class="embargo-text">
          {{ text() }}
          <a href="/api/docs" target="_blank" rel="noopener">API documentation ↗</a>
        </span>
      </div>
    }
  `,
  styles: [`
    .embargo-banner {
      display: flex;
      align-items: flex-start;
      gap: 0.6rem;
      margin: 0 0 1rem;
      padding: 0.65rem 0.9rem;
      border-radius: 10px;
      border: 1px solid rgba(245, 158, 11, 0.45);
      background: rgba(245, 158, 11, 0.12);
      color: var(--text-1);
      font-size: 0.95rem;
      line-height: 1.45;
    }
    .embargo-icon { color: var(--accent-amber); font-weight: 800; line-height: 1.45; }
    .embargo-text a { color: var(--accent-violet); font-weight: 700; margin-left: 0.25rem; white-space: nowrap; }
    .embargo-text a:hover { text-decoration: underline; }
    @media (max-width: 640px) { .embargo-banner { font-size: 0.88rem; padding: 0.55rem 0.7rem; } }
  `],
})
export class EmbargoBannerComponent {
  readonly kind = input<'downloads' | 'exports'>('downloads');
  private readonly site = inject(SiteConfigService);

  readonly show = computed(() =>
    this.kind() === 'exports' ? this.site.exportsEmbargo() : this.site.downloadsEmbargo());
  readonly text = computed(() =>
    this.kind() === 'exports' ? EXPORTS_EMBARGO_NOTICE : this.site.notice());
}
