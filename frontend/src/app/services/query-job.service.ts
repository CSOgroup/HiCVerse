import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, Subscription } from 'rxjs';

export type QueryJobStatus = 'queued' | 'running' | 'done' | 'failed' | 'cancelled';

/**
 * Run a heavy query as a server-side job (chromAPI core/jobs.py).
 *
 * The request goes out with job=1. A cached result comes straight back (200); otherwise the
 * API answers 202 with a job id, and this polls /api/v1/jobs/{id} until the job is done, then
 * fetches /result. Unsubscribing (Stop, a new query, leaving the page) cancels the job on the
 * server, which a plain aborted request could not: the query used to keep running there.
 *
 * Errors keep the shape the callers already read (`err.error.detail`).
 */
@Injectable({ providedIn: 'root' })
export class QueryJobService {
  private http = inject(HttpClient);

  run<T>(url: string, params: Record<string, any>, onStatus?: (s: QueryJobStatus) => void,
         pollMs = 1000): Observable<T> {
    return new Observable<T>(sub => {
      let jobId: string | null = null;
      let finished = false;
      let timer: ReturnType<typeof setTimeout> | undefined;
      let inner: Subscription | undefined;
      const fail = (detail: string, status = 500) => {
        finished = true;
        sub.error({ status, error: { detail } });
      };
      const passError = (e: any) => { finished = true; sub.error(e); };
      const deliver = (r: T) => { finished = true; sub.next(r); sub.complete(); };

      const poll = () => {
        inner = this.http.get<any>(`/api/v1/jobs/${jobId}`).subscribe({
          next: st => {
            onStatus?.(st.status);
            if (st.status === 'done') {
              inner = this.http.get<T>(`/api/v1/jobs/${jobId}/result`).subscribe({ next: deliver, error: passError });
            } else if (st.status === 'failed') {
              fail(st.detail ?? 'Query failed', st.status_code ?? 500);
            } else if (st.status === 'cancelled') {
              fail('Cancelled.', 499);
            } else {
              timer = setTimeout(poll, pollMs);
            }
          },
          error: passError,
        });
      };

      inner = this.http.get<any>(url, { params: { ...params, job: 'true' }, observe: 'response' }).subscribe({
        next: resp => {
          if (resp.status !== 202) { deliver(resp.body as T); return; }
          jobId = resp.body?.job_id ?? null;
          if (!jobId) { fail('The server did not return a job id.'); return; }
          onStatus?.('queued');
          timer = setTimeout(poll, Math.min(500, pollMs));
        },
        error: passError,
      });

      return () => {
        clearTimeout(timer);
        inner?.unsubscribe();
        if (jobId && !finished) {
          this.http.delete(`/api/v1/jobs/${jobId}`).subscribe({ error: () => {} });
        }
      };
    });
  }
}
