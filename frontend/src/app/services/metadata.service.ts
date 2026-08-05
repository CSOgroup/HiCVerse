import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, shareReplay, retry, defer, catchError, throwError } from 'rxjs';

/**
 * Single source for the atlas metadata table (/api/v1/metadata).
 *
 * The response is ~1 MB and was previously re-fetched by every page that needed
 * it (home, browse, visualization, chromapi, igv-view, higlass-viewer). The
 * atlas is read-only for the lifetime of a session, so a successful response is
 * shared with every later subscriber.
 *
 * Two properties are needed here, and neither `refCount` setting gives both:
 *
 *   - `refCount: true` re-fetched whenever the subscriber count hit zero, so
 *     navigating away from a page and back pulled the whole table down again.
 *   - `refCount: false` fixes that, but also caches a *failure* forever — one
 *     backend blip during startup and the UI is stuck on "failed to load" until
 *     a full page reload.
 *
 * So: share successes for the lifetime of the app, and drop the cached pipeline
 * on a terminal error so the next subscriber starts a fresh request. `retry`
 * still rides out a transient blip (e.g. chromapi restarting mid-deploy) before
 * the error is ever considered terminal.
 *
 * Consumers keep their own row mapping — only the fetch is shared.
 */
@Injectable({ providedIn: 'root' })
export class MetadataService {
  private http = inject(HttpClient);

  /** Cached pipeline; nulled on terminal failure so the next subscriber refetches. */
  private cache$: Observable<any[]> | null = null;

  /** Atlas metadata rows. First subscriber triggers the request; successes are shared. */
  readonly metadata$: Observable<any[]> = defer(() => {
    if (!this.cache$) {
      this.cache$ = this.http.get<any[]>('/api/v1/metadata').pipe(
        retry({ count: 3, delay: 1500 }),
        shareReplay({ bufferSize: 1, refCount: false }),
        catchError(err => {
          this.cache$ = null;
          return throwError(() => err);
        }),
      );
    }
    return this.cache$;
  });
}
