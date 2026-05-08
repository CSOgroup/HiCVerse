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
  resolution = '10kbp';

  // chromosome export state
  isSubmitting = false;
  errorMessage = '';
  response: ChromApiResponse | null = null;
  exportResponse: ChromosomeExportResponse | null = null;

  isExporting = false;
  exportError = '';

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

    exportChromosome(): void {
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
	    atlas_ids: atlas_ids,
	    values: values,
	    resolve_loci: true,
	};

	this.isExporting = true;
	this.exportError = '';
	this.exportResponse = null;
	this.http.post<ChromosomeExportResponse>(
	    '/api/v1/exports/chromosome',
	    payload
	).subscribe({
	    next: (res) => {
		this.exportResponse = res;
		this.isExporting = false;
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
	this.chrom = 'chr1';
	this.resolution = '100kbp';
	this.sampleText = '';
	this.selectedValues = 'all';
	this.exportResponse = null;
	this.exportError = '';
    }	
}
