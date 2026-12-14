import { TestBed } from '@angular/core/testing';

import { EMBARGO_NOTICE, SiteConfigService } from './site-config.service';

describe('SiteConfigService', () => {
  const realFetch = globalThis.fetch;
  afterEach(() => { globalThis.fetch = realFetch; });

  function mockFetch(body: unknown, ok = true) {
    globalThis.fetch = (async () => ({ ok, json: async () => body })) as unknown as typeof fetch;
  }

  it('reads the embargo flags and notice from /api/v1/site/config', async () => {
    mockFetch({ downloads_embargo: true, exports_embargo: false, embargo_notice: 'Held until publication.' });
    const site = TestBed.inject(SiteConfigService);
    await site.load();
    expect(site.downloadsEmbargo()).toBe(true);
    expect(site.exportsEmbargo()).toBe(false);
    expect(site.notice()).toBe('Held until publication.');
  });

  it('reads whether "Your regions" is live, off by default', async () => {
    const site = TestBed.inject(SiteConfigService);
    expect(site.regionsEnabled()).toBe(false);
    mockFetch({ downloads_embargo: false, exports_embargo: false, regions_enabled: true });
    await site.load();
    expect(site.regionsEnabled()).toBe(true);
  });

  it('fails open when the API errors', async () => {
    mockFetch({}, false);
    const site = TestBed.inject(SiteConfigService);
    await site.load();
    expect(site.downloadsEmbargo()).toBe(false);
    expect(site.notice()).toBe(EMBARGO_NOTICE);
  });

  it('fails open when the request throws', async () => {
    globalThis.fetch = (async () => { throw new Error('offline'); }) as unknown as typeof fetch;
    const site = TestBed.inject(SiteConfigService);
    await site.load();
    expect(site.downloadsEmbargo()).toBe(false);
  });
});
