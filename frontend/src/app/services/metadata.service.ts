import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, shareReplay, retry } from 'rxjs';

/**
 * Single source for the atlas metadata table (/api/v1/metadata).
 *
 * The response is ~1 MB and was previously re-fetched by every page that needed
 * it (home, browse, visualization, chromapi, igv-view, higlass-viewer). The
 * atlas is read-only for the lifetime of a session, so a successful response is
 * shared with every later subscriber.
 *
 * Resilience: `retry` rides out a transient backend blip (e.g. chromapi
 * restarting during a deploy), and `refCount: true` means a *failed* request is
 * NOT cached forever — once subscribers re-subscribe it re-fetches, so the UI
 * self-heals instead of getting stuck on "failed to load" until a full reload.
 *
 * Consumers keep their own row mapping — only the fetch is shared.
 */
@Injectable({ providedIn: 'root' })
export class MetadataService {
  private http = inject(HttpClient);

  /** Atlas metadata rows. First subscriber triggers the request; errors retry, not cached. */
  readonly metadata$: Observable<any[]> = this.http
    .get<any[]>('/api/v1/metadata')
    .pipe(
      retry({ count: 3, delay: 1500 }),
      shareReplay({ bufferSize: 1, refCount: true }),
    );
}
