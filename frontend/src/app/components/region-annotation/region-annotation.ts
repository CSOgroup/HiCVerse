import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { FormsModule } from '@angular/forms';
import { Subscription, filter, switchMap, takeWhile, timer } from 'rxjs';
import { MetadataService } from '../../services/metadata.service';
import { SiteConfigService } from '../../services/site-config.service';

/** GET /api/v1/exports/regions/{job}/status → result.summary (chromapi/services/region_annotation.py). */
interface RegionSummary {
  n_regions: number;
  n_regions_annotated: number;
  n_maps: number;
  median_frac_A: number | null;
  median_frac_in_tad: number | null;
  frac_A_histogram: number[];
  level_share: Record<string, number | null>;
  by_lineage: { lineage: string; mean_frac_A: number; mean_frac_in_tad: number | null; n_maps: number }[];
  min_group: number;
  skipped_other_chromosomes: number;
}

interface JobStatus {
  job_id: string;
  status: string;
  result?: { summary: RegionSummary; download_url: string };
  error?: string;
}

const LEVELS = ['A.1.1', 'A.1.2', 'A.2.1', 'A.2.2', 'B.1.1', 'B.1.2', 'B.2.1', 'B.2.2'];

/**
 * "Your regions": upload a BED, choose a cohort, and see where the regions sit in the 3D domains of every
 * selected map (A/B and CALDER sub-compartments, inside TADs), overall and per lineage.
 *
 * Zoneless: every value the template reads is a signal; the job is polled with an RxJS timer that is
 * cancelled on a new submission and on destroy.
 */
@Component({
  selector: 'app-region-annotation',
  standalone: true,
  imports: [FormsModule],
  templateUrl: './region-annotation.html',
  styleUrl: './region-annotation.css',
})
export class RegionAnnotationComponent {
  private http = inject(HttpClient);
  private destroyRef = inject(DestroyRef);
  readonly site = inject(SiteConfigService);

  readonly LEVELS = LEVELS;
  readonly file = signal<File | null>(null);
  readonly lineage = signal('');
  readonly disease = signal('Healthy');
  readonly deepOnly = signal(true);

  readonly lineages = signal<string[]>([]);
  readonly submitting = signal(false);
  readonly status = signal<string>('');
  readonly error = signal<string>('');
  readonly queued = signal<{ n_maps: number; n_regions: number; skipped_other_chromosomes: number } | null>(null);
  readonly summary = signal<RegionSummary | null>(null);
  readonly jobId = signal<string>('');

  readonly histMax = computed(() => Math.max(1, ...(this.summary()?.frac_A_histogram ?? [1])));
  readonly running = computed(() => ['queued', 'pending', 'started', 'received'].includes(this.status()));

  private poll?: Subscription;

  constructor() {
    inject(MetadataService).metadata$.pipe(takeUntilDestroyed()).subscribe({
      next: rows => this.lineages.set(
        [...new Set(rows.map(r => r.AtlasCellLineage).filter((x: unknown) => typeof x === 'string' && x))].sort() as string[]),
      error: () => this.lineages.set([]),
    });
  }

  onFile(ev: Event): void {
    const f = (ev.target as HTMLInputElement).files?.[0] ?? null;
    this.file.set(f);
    this.error.set('');
  }

  submit(): void {
    const f = this.file();
    if (!f) { this.error.set('Choose a BED file first.'); return; }
    const form = new FormData();
    form.append('file', f, f.name);
    if (this.lineage()) form.append('AtlasCellLineage', this.lineage());
    if (this.disease()) form.append('DiseaseType', this.disease());
    if (this.deepOnly()) form.append('min_cis_contacts', '100000000');

    this.poll?.unsubscribe();
    this.summary.set(null);
    this.queued.set(null);
    this.error.set('');
    this.submitting.set(true);
    this.http.post<{ job_id: string; n_maps: number; n_regions: number; skipped_other_chromosomes: number }>(
      '/api/v1/exports/regions', form).subscribe({
      next: r => {
        this.submitting.set(false);
        this.queued.set(r);
        this.jobId.set(r.job_id);
        this.status.set('queued');
        this.poll = timer(0, 2000).pipe(
          switchMap(() => this.http.get<JobStatus>(`/api/v1/exports/regions/${r.job_id}/status`)),
          filter(s => s.job_id === this.jobId()),
          takeWhile(s => !['success', 'failure'].includes(s.status), true),
          takeUntilDestroyed(this.destroyRef),
        ).subscribe({
          next: s => {
            this.status.set(s.status);
            if (s.status === 'success' && s.result) this.summary.set(s.result.summary);
            if (s.status === 'failure') this.error.set(s.error ?? 'The annotation failed.');
          },
          error: () => this.error.set('Lost contact with the server while waiting for the result.'),
        });
      },
      error: (e: HttpErrorResponse) => {
        this.submitting.set(false);
        this.error.set(typeof e.error?.detail === 'string' ? e.error.detail : `Request failed (${e.status}).`);
      },
    });
  }

  download(format: 'tsv' | 'parquet'): string {
    return `/api/v1/exports/regions/${this.jobId()}/download?format=${format}`;
  }

  pct(v: number | null | undefined): string {
    return v == null ? '–' : `${Math.round(v * 100)}%`;
  }
}
