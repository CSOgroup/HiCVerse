import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, shareReplay } from 'rxjs';

/**
 * Single source for the atlas metadata table (/api/v1/metadata).
 *
 * The response is ~1 MB and was previously re-fetched by every page that needed
 * it (home, browse, visualization, chromapi, igv-view, higlass-viewer). The
 * atlas is read-only for the lifetime of a session, so the request is made once
 * and replayed to every later subscriber.
 *
 * Consumers keep their own row mapping — only the fetch is shared.
 */
@Injectable({ providedIn: 'root' })
export class MetadataService {
  private http = inject(HttpClient);

  /** Cached atlas metadata rows. First subscriber triggers the request. */
  readonly metadata$: Observable<any[]> = this.http
    .get<any[]>('/api/v1/metadata')
    .pipe(shareReplay({ bufferSize: 1, refCount: false }));
}
