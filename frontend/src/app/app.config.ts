import { ApplicationConfig, inject, provideAppInitializer } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import {
  provideRouter,
  withInMemoryScrolling,
  withRouterConfig,
} from '@angular/router';
import { routes } from './app.routes';
import { SiteConfigService } from './services/site-config.service';

export const appConfig: ApplicationConfig = {
  providers: [
    provideHttpClient(),
    // Download embargo flags (GET /api/v1/site/config) before the first paint, so the notice
    // banner does not push the page down when it arrives. Fail-open with a short timeout.
    provideAppInitializer(() => inject(SiteConfigService).load()),
    provideRouter(
      routes,

      // Angular defaults scrollPositionRestoration to 'disabled', which keeps the
      // window offset across a route change. The topbar is position:sticky (app.css),
      // so the nav stays clickable however far down the page you are — click
      // "Collection" from the bottom of a long /visualize and the component swaps
      // underneath you while you stay thousands of pixels down, looking at the middle
      // of the new page with an unchanged header above it. The page reads as though
      // nothing happened at all.
      //
      // 'enabled' rather than 'top': forward navigations go to the top, but back and
      // forward restore where you actually were, which is the behaviour you want when
      // returning to a filtered Collection or a scrolled Visualize.
      //
      // anchorScrolling is the same story — home.ts's "See the schema" links to
      // /about with fragment 'metadata-roadmap' (the section id exists at
      // about.html:53), and without this it silently lands at the top of the page.
      withInMemoryScrolling({
        scrollPositionRestoration: 'enabled',
        anchorScrolling: 'enabled',
      }),

      // Clicking the nav entry for the section you are already in is ignored by
      // default, so "Visualize" does nothing when you are on /visualize — no way back
      // to the top of the section short of scrolling by hand. 'reload' re-runs the
      // navigation so the scroller above returns to the top. Components are still
      // reused, so filters and loaded profiles survive; this resets the view, not the
      // work.
      withRouterConfig({ onSameUrlNavigation: 'reload' }),
    ),
  ],
};
