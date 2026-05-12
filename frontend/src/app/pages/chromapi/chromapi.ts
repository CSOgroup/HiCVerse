import { CommonModule } from '@angular/common';
import { Component, ChangeDetectorRef } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { HttpClient, HttpClientModule } from '@angular/common/http';

type ChromApiResponse = {
  job_id: string;
  chrom: string;
  resolution: string;
  n_chunks: number;
  n_rows_total: number;
  download_tsv_gz: string;
  download_parquet: string;
  summary_url: string;
};

type ValueColumn = 'RawCount' | 'BalancedCount' | 'KR_OE';

type ChromosomeExportRequest = {
  chrom: string;
  resolution: string;
  atlas_ids: string[];
  values: ValueColumn[];
  resolve_loci?: boolean;
};


type ChromosomeExportResponse = {
  export_id: string;
  status: string;
  n_rows: number;
  n_samples: number;
  file_name: string;
  download_url: string;
};

type ChromosomeExportStartResponse = {
  task_id: string;
  status: string;
};

type ChromosomeExportStatusResponse = {
  task_id: string;
  status: string;
  result?: ChromosomeExportResponse;
  error?: string;
};

@Component({
  selector: 'app-chromapi',
  standalone: true,
  imports: [CommonModule, FormsModule, HttpClientModule],
  templateUrl: './chromapi.html',
    styleUrl: './chromapi.css',
})

export class ChromapiComponent {
    // loop annotation state
  selectedFile: File | null = null;
  chrom = 'chr1';
  resolution = '100kbp';

  // chromosome export state
  isSubmitting = false;
  errorMessage = '';
  response: ChromApiResponse | null = null;
  exportResponse: ChromosomeExportResponse | null = null;

  isExporting = false;
  exportError = '';

  exportTaskId = '';
  exportStatus = '';
  pollTimer: any = null;

  sampleText = '';
  selectedValues = 'all';

    constructor(private http: HttpClient,
		private cdr: ChangeDetectorRef) {}
    
  onFileSelected(event: Event): void {
    const input = event.target as HTMLInputElement;
    if (!input.files || input.files.length === 0) {
      this.selectedFile = null;
      return;
    }

    this.selectedFile = input.files[0];
    this.errorMessage = '';
    this.response = null;
  }

  submit(): void {
    if (!this.selectedFile) {
      this.errorMessage = 'Please select a BEDPE or TSV file.';
      return;
    }

    const formData = new FormData();
    formData.append('file', this.selectedFile);
    formData.append('chrom', this.chrom);
    formData.append('resolution', this.resolution);

    this.isSubmitting = true;
    this.errorMessage = '';
    this.response = null;

    this.http.post<ChromApiResponse>('/api/v1/loops/annotate', formData).subscribe({
      next: (res) => {
        this.response = res;
        this.isSubmitting = false;
      },
      error: (err) => {
        this.errorMessage =
          err?.error?.detail ?? 'Loop annotation failed. Please try again.';
        this.isSubmitting = false;
      },
    });
  }
    stopPolling(): void {
	if (this.pollTimer) {
	    clearInterval(this.pollTimer);
	    this.pollTimer = null;
	}
    }
    
    exportChromosome(): void {
	this.stopPolling();
	
	const atlas_ids = this.sampleText
	    .split(',')
	    .map(s => s.trim())
	    .filter(Boolean);

	const values: ValueColumn[] =
	    this.selectedValues === 'all'
	    ? ['RawCount', 'BalancedCount', 'KR_OE']
	    : [this.selectedValues as ValueColumn];

	const payload: ChromosomeExportRequest = {
	    chrom: this.chrom,
	    resolution: this.resolution,
	    atlas_ids,
	    values,
	    resolve_loci: true,
	};

	this.isExporting = true;
	this.exportError = '';
	this.exportResponse = null;
	this.exportTaskId = '';
	this.exportStatus = 'queued';

	this.http.post<ChromosomeExportStartResponse>(
	    '/api/v1/exports/chromosome',
	    payload
	).subscribe({
	    next: (res) => {
		this.exportTaskId = res.task_id;
		this.exportStatus = res.status;
		this.pollChromosomeExport(res.task_id);
		this.cdr.detectChanges();
	    },
	    error: (err) => {
		this.exportError =
		    err?.error?.detail ?? 'Chromosome export failed.';
		this.isExporting = false;
		this.cdr.detectChanges();
	    },
	});
    }
    pollChromosomeExport(taskId: string): void {
	this.stopPolling();

	this.pollTimer = setInterval(() => {
	    this.http.get<ChromosomeExportStatusResponse>(
		`/api/v1/exports/chromosome/${taskId}`
	    ).subscribe({
		next: (res) => {
		    this.exportStatus = res.status;

		    if (res.status === 'success' && res.result) {
			this.exportResponse = res.result;
			this.isExporting = false;
			this.stopPolling();
		    }

		    if (res.status === 'failure') {
			this.exportError =
			    res.error ?? 'Chromosome export failed.';
			this.isExporting = false;
			this.stopPolling();
		    }

		    this.cdr.detectChanges();
		},
		error: (err) => {
		    this.exportError =
			err?.error?.detail ?? 'Could not check export status.';
		    this.isExporting = false;
		    this.stopPolling();
		    this.cdr.detectChanges();
		},
	    });
	}, 2000);
    }
    
    downloadChromosomeExport(): void {
	if (!this.exportResponse) return;
	window.open('/api/v1' + this.exportResponse.download_url, '_blank');
    }
    
  reset(): void {
    this.selectedFile = null;
    this.response = null;
    this.errorMessage = '';
    this.chrom = 'chr1';
    this.resolution = '100kbp';
  }
    
    resetExport(): void {
	this.stopPolling();
	
	this.chrom = 'chr1';
	this.resolution = '100kbp';
	this.sampleText = '';
	this.selectedValues = 'all';
	this.exportResponse = null;
	this.exportError = '';
	this.exportTaskId = '';
	this.exportStatus = '';
	this.isExporting = false;

	if (this.pollTimer) {
	    clearInterval(this.pollTimer);
	    this.pollTimer = null;
	}
    }   
}
