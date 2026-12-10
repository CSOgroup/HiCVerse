import { TestBed } from '@angular/core/testing';

import { EmbargoBannerComponent } from './embargo-banner';
import { SiteConfigService } from '../../services/site-config.service';

describe('EmbargoBannerComponent', () => {
  async function render(downloads: boolean, exports = false, kind?: 'exports') {
    await TestBed.configureTestingModule({ imports: [EmbargoBannerComponent] }).compileComponents();
    const site = TestBed.inject(SiteConfigService);
    site.downloadsEmbargo.set(downloads);
    site.exportsEmbargo.set(exports);
    const fixture = TestBed.createComponent(EmbargoBannerComponent);
    if (kind) fixture.componentRef.setInput('kind', kind);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('renders nothing when downloads are open', async () => {
    const el = await render(false);
    expect(el.querySelector('.embargo-banner')).toBeNull();
  });

  it('shows the publication notice with a link to the API docs when downloads are embargoed', async () => {
    const el = await render(true);
    const banner = el.querySelector('.embargo-banner');
    expect(banner).not.toBeNull();
    expect(banner!.textContent).toContain('upon publication');
    expect(el.querySelector('a')!.getAttribute('href')).toBe('/api/docs');
  });

  it('the exports variant follows the exports flag only', async () => {
    const el = await render(true, false, 'exports');
    expect(el.querySelector('.embargo-banner')).toBeNull();
  });
});
