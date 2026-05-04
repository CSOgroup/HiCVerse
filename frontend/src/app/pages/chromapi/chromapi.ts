import { CommonModule } from '@angular/common';
import { Component } from '@angular/core';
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

@Component({
  selector: 'app-chromapi',
  standalone: true,
  imports: [CommonModule, FormsModule, HttpClientModule],
  templateUrl: './chromapi.html',
  styleUrl: './chromapi.css',
})
export class ChromapiComponent {
  selectedFile: File | null = null;
  chrom = 'chr1';
  resolution = '10kbp';

  isSubmitting = false;
  errorMessage = '';
  response: ChromApiResponse | null = null;

  constructor(private http: HttpClient) {}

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

  reset(): void {
    this.selectedFile = null;
    this.response = null;
    this.errorMessage = '';
    this.chrom = 'chr1';
    this.resolution = '10kbp';
  }
}
