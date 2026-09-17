import { Component, Input, OnChanges, SimpleChanges, inject, signal } from '@angular/core';
import { NgClass, NgFor, NgIf, NgTemplateOutlet } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpClient } from '@angular/common/http';

type MapRow = { [key: string]: any };
type FieldGroup = 'name' | 'bio' | 'disease' | 'hic' | 'context' | 'origin' | 'data';
type FieldDef = {
  key: string;
  label: string;
  hint?: string;
  options?: string[];
  group?: FieldGroup;
  hidden?: boolean;
};
type CompletedField = { value: string; source: string };
type CompleteResponse = { raw_fetched: boolean; fields: Record<string, CompletedField> };

/**
 * "Request addition": a submission form for one new sample. The submitter can enter
 * an accession + free-text description and press "Complete with AI" to auto-fill the
 * metadata (fetched from GEO + mapped onto the controlled vocabulary), review/edit,
 * then submit for curator review. Falls back to fully manual entry with datalist
 * autocomplete. CSV download is kept for power users.
 */
@Component({
  selector: 'app-sample-request',
  standalone: true,
  imports: [NgIf, NgFor, NgClass, NgTemplateOutlet, FormsModule],
  templateUrl: './sample-request.html',
  styleUrl: './sample-request.css',
})
export class SampleRequestComponent implements OnChanges {
  /** The existing collection, used to auto-suggest the next AtlasID + datalists. */
  @Input() data: MapRow[] = [];

  private readonly http = inject(HttpClient);

  // CSV column order. `key` is both the CSV header and the form model key; `label`
  // is what the UI shows.
  readonly fields: FieldDef[] = [
    // Auto-assigned at ingestion — kept in the model + CSV but hidden from the submitter.
    { key: 'AtlasID', label: 'Atlas ID', hidden: true },

    { key: 'AtlasEntry', label: 'Sample name (unique verbose atlas entry)', group: 'name' },

    { key: 'AtlasSampleGroup', label: 'Sample group', group: 'bio' },
    {
      key: 'AtlasSampleType',
      label: 'Sample type',
      hint: 'One of: Cell line · InVitro Differentiated · Primary · Tissue',
      group: 'bio',
    },
    { key: 'AtlasSampleSubtype', label: 'Sample subtype', group: 'bio' },
    { key: 'AtlasTissue', label: 'Tissue', group: 'bio' },
    { key: 'AtlasGermline', label: 'Germline', group: 'bio' },
    { key: 'AtlasCellLineage', label: 'Cell lineage', group: 'bio' },
    { key: 'AtlasCellType', label: 'Cell type', group: 'bio' },
    { key: 'AtlasCellSubtype', label: 'Cell subtype', group: 'bio' },

    { key: 'DiseaseType', label: 'Disease type', group: 'disease' },
    { key: 'CancerType', label: 'Cancer type', group: 'disease' },
    { key: 'TCGAcode', label: 'TCGA code', group: 'disease' },

    // Technical — Hi-C
    //
    // No Genome field: everything hicVerse serves is hg38, so a submitter has nothing to
    // choose. The source assembly is not lost — InputHicData records it (hg19_map,
    // hg38_hic, fastq, ...) and is filled during processing, not by the submitter.
    { key: 'Assay', label: 'Assay', group: 'hic' },
    { key: 'RE_type', label: 'RE type', group: 'hic' },
    { key: 'Included_Trans_Contacts', label: 'Trans contacts included', group: 'hic' },

    // Provenance — Context
    { key: 'Treatment', label: 'Treatment', group: 'context' },
    { key: 'GeneticMod', label: 'Genetic modification', group: 'context' },

    // Provenance — Origin
    { key: 'LabOfOrigin', label: 'Lab of origin', group: 'origin' },
    { key: 'Hyperlink', label: 'Hyperlink (to publication)', group: 'origin' },
    {
      key: 'PaperDOI',
      label: 'Paper DOI',
      hint: 'Just the DOI, e.g. 10.1093/nar/gkae271 — not the full doi.org URL. '
          + 'It makes every sample from one paper findable together.',
      group: 'origin',
    },

    {
      key: 'FileLink',
      label: 'Data download link (.hic / .mcool / .pairs)',
      hint: 'Paste a public download URL (GEO, Zenodo, your server) — we fetch it during review.',
      group: 'data',
    },
    {
      key: 'FileFormat',
      label: 'Data file format',
      options: ['mcool', 'hic', 'pairs', 'other'],
      group: 'data',
    },
  ];

  /** AtlasEntry naming convention, shown as inline help. */
  readonly atlasEntryPattern = 'AccessionID_Description_SampleType_Disease';
  readonly atlasEntryExample = 'GSE222388_K562_CellLine_Cancer';

  /** Fields that must be filled for the form to read as "complete" (Submit lights up). */
  private readonly requiredKeys = [
    'AtlasEntry', 'AtlasSampleGroup', 'AtlasSampleType', 'AtlasTissue',
    'AtlasCellLineage', 'DiseaseType', 'Assay',
    'FileLink', 'FileFormat',
  ];
  /** Disease fields that only make sense for cancer samples. */
  private readonly cancerOnlyKeys = new Set(['CancerType', 'TCGAcode']);

  entry: Record<string, string> = this.blankEntry();
  rows = signal<Record<string, string>[]>([]);
  message = signal('');

  // Submitter contact + free-text description that feed the AI completion.
  email = '';
  description = '';

  // Per-field provenance from the last AI completion, used to colour the labels.
  fieldSource = signal<Record<string, string>>({});
  completing = signal(false);
  submitting = signal(false);

  // Fields whose values are unique per sample — no autocomplete offered.
  private readonly noSuggest = new Set(['AtlasID', 'AtlasEntry', 'Hyperlink', 'FileLink', 'FileFormat']);
  // key → sorted unique existing values, used for datalist autocomplete.
  suggestions: Record<string, string[]> = {};

  ngOnChanges(_: SimpleChanges): void {
    // Auto-fill the AtlasID only while it hasn't been touched, so recomputing
    // (e.g. data arriving) doesn't clobber what the user typed.
    if (!this.entry['AtlasID']) {
      this.entry['AtlasID'] = this.nextAtlasId();
    }
    this.buildSuggestions();
  }

  private buildSuggestions(): void {
    const map: Record<string, string[]> = {};
    for (const f of this.fields) {
      if (this.noSuggest.has(f.key)) continue;
      const vals = new Set<string>();
      for (const row of this.data ?? []) {
        const v = row[f.key];
        if (typeof v === 'string' && v.trim()) vals.add(v.trim());
      }
      if (vals.size > 0) map[f.key] = [...vals].sort();
    }
    this.suggestions = map;
  }

  private blankEntry(): Record<string, string> {
    const e: Record<string, string> = {};
    for (const f of this.fields) e[f.key] = '';
    return e;
  }

  /** Suggest the next AtlasID by incrementing the highest one in the collection. */
  private nextAtlasId(): string {
    const ids = [
      ...(this.data ?? []).map(r => String(r['AtlasID'] ?? '')),
      ...this.rows().map(r => r['AtlasID'] ?? ''),
    ].filter(Boolean);

    let best: { prefix: string; num: number; width: number } | null = null;
    for (const id of ids) {
      const m = /^(.*?)(\d+)$/.exec(id);
      if (!m) continue;
      const num = Number(m[2]);
      if (!best || num > best.num) {
        best = { prefix: m[1], num, width: m[2].length };
      }
    }

    if (!best) return '';
    return best.prefix + String(best.num + 1).padStart(best.width, '0');
  }

  /** Fields belonging to a group (excludes hidden ones), for the template sections. */
  fieldsIn(group: FieldGroup): FieldDef[] {
    return this.fields.filter(f => f.group === group && !f.hidden);
  }

  /** Whether a disease field is cancer-only (hidden unless the sample is a cancer). */
  isCancerOnly(key: string): boolean {
    return this.cancerOnlyKeys.has(key);
  }

  /** True once DiseaseType names a cancer — reveals the cancer-only fields. */
  showCancerFields(): boolean {
    return /cancer/i.test((this.entry['DiseaseType'] || '').trim());
  }

  /**
   * Label colour: one consistent system.
   *   inferred → amber, novel → red (AI warnings), else filled → green, else empty → neutral.
   */
  labelClass(key: string): string {
    const src = this.fieldSource()[key];
    if (src === 'inferred') return 'lab-amber';
    if (src === 'novel') return 'lab-red';
    return (this.entry[key] || '').trim() ? 'lab-green' : 'lab-empty';
  }

  /** All required fields (+ a valid email) are filled → Submit turns branded. */
  isComplete(): boolean {
    return this.isEmailValid() && this.requiredKeys.every(k => (this.entry[k] || '').trim());
  }

  private isEmailValid(): boolean {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(this.email.trim());
  }

  /** Ask the backend to fetch + auto-complete the metadata for this sample. */
  completeWithAI(): void {
    if (!this.isEmailValid()) {
      this.message.set('Enter a valid email before using AI completion.');
      return;
    }
    // Give the accession detector everything that might hold an ID.
    const accession = [this.entry['AtlasEntry'], this.entry['FileLink'], this.entry['Hyperlink']]
      .filter(Boolean)
      .join(' ');
    if (!accession && !this.description.trim()) {
      this.message.set('Add an Atlas Entry / accession or a description for the AI to work with.');
      return;
    }

    // Only send fields the user has already filled (excluding the auto AtlasID).
    const partial: Record<string, string> = {};
    for (const f of this.fields) {
      if (f.key === 'AtlasID') continue;
      const v = (this.entry[f.key] || '').trim();
      if (v) partial[f.key] = v;
    }

    this.completing.set(true);
    this.message.set('');
    this.http
      .post<CompleteResponse>('/api/v1/submissions/complete', {
        accession,
        description: this.description,
        submitter_email: this.email,
        partial,
      })
      .subscribe({
        next: res => {
          const sources: Record<string, string> = {};
          for (const [key, cf] of Object.entries(res.fields ?? {})) {
            if (cf.value) this.entry[key] = cf.value;
            sources[key] = cf.source;
          }
          this.fieldSource.set(sources);
          this.completing.set(false);
          const note = res.raw_fetched ? '' : ' (no repository record found — used your description only)';
          this.message.set(`AI completed the metadata — please review the highlighted fields.${note}`);
        },
        error: err => {
          this.completing.set(false);
          const detail = err?.error?.detail;
          this.message.set(detail || 'AI completion is unavailable right now. You can still fill the form manually.');
        },
      });
  }

  /** Submit the current entry to the backend for curator review. */
  submitRequest(): void {
    if (!this.isEmailValid()) {
      this.message.set('Enter a valid email before submitting.');
      return;
    }
    if (!this.entry['AtlasEntry']?.trim()) {
      this.message.set('An Atlas Entry (sample name / accession) is required.');
      return;
    }
    const link = (this.entry['FileLink'] || '').trim();
    if (link && !/^https?:\/\/\S+$/i.test(link)) {
      this.message.set('The data download link must be a valid http(s) URL.');
      return;
    }
    if (link && !(this.entry['FileFormat'] || '').trim()) {
      this.message.set('Please choose the data file format for the provided link.');
      return;
    }

    this.submitting.set(true);
    this.message.set('');
    this.http
      .post('/api/v1/submissions', {
        submitter_email: this.email,
        description: this.description,
        fields: { ...this.entry },
        provenance: this.fieldSource(),
      })
      .subscribe({
        next: () => {
          this.submitting.set(false);
          this.message.set('Thank you — your submission was received and is pending review.');
          this.resetForm();
        },
        error: err => {
          this.submitting.set(false);
          const detail = err?.error?.detail;
          this.message.set(detail || 'Submission failed. Please try again, or download the CSV and email it.');
        },
      });
  }

  private resetForm(): void {
    this.entry = this.blankEntry();
    this.entry['AtlasID'] = this.nextAtlasId();
    this.description = '';
    this.fieldSource.set({});
  }

  addSample(): void {
    if (!this.entry['AtlasEntry']?.trim()) {
      this.message.set('A sample name (Atlas Entry) is required before adding a sample.');
      return;
    }
    this.rows.update(rows => [...rows, { ...this.entry }]);
    this.entry = this.blankEntry();
    this.entry['AtlasID'] = this.nextAtlasId();
    this.fieldSource.set({});
    this.message.set('');
  }

  removeRow(index: number): void {
    this.rows.update(rows => rows.filter((_, i) => i !== index));
    if (!this.entry['AtlasID']) this.entry['AtlasID'] = this.nextAtlasId();
  }

  clearAll(): void {
    this.rows.set([]);
    this.resetForm();
    this.message.set('');
  }

  /** Rows to export: the accumulated sheet, or the current form if none added. */
  private exportRows(): Record<string, string>[] {
    if (this.rows().length > 0) return this.rows();
    if (this.entry['AtlasEntry']?.trim()) return [{ ...this.entry }];
    return [];
  }

  private escapeCsv(value: any): string {
    if (value === null || value === undefined) return '';
    const text = String(value);
    if (text.includes(',') || text.includes('"') || text.includes('\n')) {
      return `"${text.replace(/"/g, '""')}"`;
    }
    return text;
  }

  private buildCsv(rows: Record<string, string>[]): string {
    const header = this.fields.map(f => f.key).join(',');
    const body = rows.map(row =>
      this.fields.map(f => this.escapeCsv(row[f.key])).join(',')
    );
    return [header, ...body].join('\n');
  }

  downloadCsv(): void {
    const rows = this.exportRows();
    if (rows.length === 0) {
      this.message.set('Fill in at least the sample name, then add a sample or download.');
      return;
    }
    const csv = this.buildCsv(rows);
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'hicverse_sample_request.csv';
    link.click();
    window.URL.revokeObjectURL(url);
    this.message.set('');
  }
}
