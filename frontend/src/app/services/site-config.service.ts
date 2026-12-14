import { Injectable, signal } from '@angular/core';

/** Shape of GET /api/v1/site/config (chromapi/core/embargo.py). */
interface SiteConfig {
  downloads_embargo: boolean;
  exports_embargo: boolean;
  embargo_notice: string;
  contact: string;
  regions_enabled: boolean;
}

/** Shown when the API does not send its own wording. */
export const EMBARGO_NOTICE =
  'Data downloads (.mcool maps, subcompartments, metadata table) will be available upon publication ' +
  'of the HiCVerse papers. Until then, explore the atlas here and through the API.';

export const EXPORTS_EMBARGO_NOTICE =
  'Bulk exports will be available upon publication of the HiCVerse papers. Until then, explore the ' +
  'atlas here and through the query API.';

/**
 * Deployment settings the UI needs before it renders: whether file downloads and bulk
 * exports are held back until publication (DOWNLOADS_EMBARGO / EXPORTS_EMBARGO on the API).
 *
 * Loaded once by an app initializer (app.config.ts), so the notice banner is in place on the
 * first paint instead of pushing the page down when it arrives. Fail-open: if the API cannot
 * be reached within the timeout, every control stays enabled and the API's own 403 is the
 * backstop for anything that should have been embargoed.
 */
@Injectable({ providedIn: 'root' })
export class SiteConfigService {
  readonly downloadsEmbargo = signal(false);
  readonly exportsEmbargo = signal(false);
  readonly notice = signal(EMBARGO_NOTICE);
  /** "Your regions" in Query & Export is live (REGIONS_ENABLED); otherwise shown as coming soon. */
  readonly regionsEnabled = signal(false);

  async load(timeoutMs = 2500): Promise<void> {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      const res = await fetch('/api/v1/site/config', { signal: ctrl.signal });
      if (!res.ok) return;
      const cfg = (await res.json()) as Partial<SiteConfig>;
      this.downloadsEmbargo.set(!!cfg.downloads_embargo);
      this.exportsEmbargo.set(!!cfg.exports_embargo);
      if (cfg.embargo_notice) this.notice.set(cfg.embargo_notice);
      this.regionsEnabled.set(!!cfg.regions_enabled);
    } catch {
      // Offline, slow or older API without the endpoint: keep the defaults (no embargo).
    } finally {
      clearTimeout(timer);
    }
  }
}
