import { Component, Input, OnChanges, SimpleChanges, signal } from '@angular/core';
import { NgFor, NgIf } from '@angular/common';
import { FormsModule } from '@angular/forms';

type MapRow = { [key: string]: any };
type FieldDef = { key: string; label: string; hint?: string };

/**
 * "Request addition": a submission form that lets a user describe one or more
 * new samples, accumulate them into a sample sheet, and either download the
 * sheet as CSV or email it to the atlas maintainer. Fully client-side — no
 * backend endpoint is involved.
 */
@Component({
  selector: 'app-sample-request',
  standalone: true,
  imports: [NgIf, NgFor, FormsModule],
  templateUrl: './sample-request.html',
  styleUrl: './sample-request.css',
})
export class SampleRequestComponent implements OnChanges {
  /** The existing collection, used to auto-suggest the next AtlasID. */
  @Input() data: MapRow[] = [];

  readonly maintainerEmail = 'karol.piera@unil.ch';

  // CSV column order requested by the user. `key` is both the CSV header and
  // the form model key; `label` is what the UI shows.
  readonly fields: FieldDef[] = [
    { key: 'AtlasID', label: 'Atlas ID' },
    { key: 'AtlasEntry', label: 'Atlas Entry' },
    { key: 'AtlasSampleGroup', label: 'Sample group' },
    { key: 'AtlasSampleType', label: 'Sample type' },
    { key: 'AtlasSampleSubtype', label: 'Sample subtype' },
    { key: 'AtlasOrgan', label: 'Organ' },
    { key: 'AtlasGermline', label: 'Germline' },
    { key: 'AtlasCellLineage', label: 'Cell lineage' },
    { key: 'AtlasCellType', label: 'Cell type' },
    { key: 'AtlasCellSubtype', label: 'Cell subtype' },
    { key: 'DiseaseType', label: 'Disease type' },
    { key: 'CancerType', label: 'Cancer type' },
    { key: 'TCGAcode', label: 'TCGA code' },
    { key: 'Treatment', label: 'Treatment' },
    { key: 'LabOfOrigin', label: 'Lab of origin' },
    { key: 'GeneticMod', label: 'Genetic modification' },
    { key: 'Source', label: 'Source' },
    { key: 'Genome', label: 'Genome' },
    { key: 'Included_Trans_Contacts', label: 'Trans contacts included' },
    { key: 'Hyperlink', label: 'Hyperlink (to publication)' },
    {
      key: 'FileLink',
      label: 'Link to file / GEO accession / paper',
      hint: 'Direct upload will be supported in release 2.',
    },
    { key: 'Assay', label: 'Assay' },
    { key: 'RE_type', label: 'RE type' },
  ];

  entry: Record<string, string> = this.blankEntry();
  rows = signal<Record<string, string>[]>([]);
  message = signal('');

  // Fields whose values are unique per sample — no autocomplete offered.
  private readonly noSuggest = new Set(['AtlasID', 'AtlasEntry', 'Hyperlink', 'FileLink']);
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

  addSample(): void {
    if (!this.entry['AtlasID']?.trim()) {
      this.message.set('Atlas ID is required before adding a sample.');
      return;
    }
    this.rows.update(rows => [...rows, { ...this.entry }]);
    this.entry = this.blankEntry();
    this.entry['AtlasID'] = this.nextAtlasId();
    this.message.set('');
  }

  removeRow(index: number): void {
    this.rows.update(rows => rows.filter((_, i) => i !== index));
    if (!this.entry['AtlasID']) this.entry['AtlasID'] = this.nextAtlasId();
  }

  clearAll(): void {
    this.rows.set([]);
    this.entry = this.blankEntry();
    this.entry['AtlasID'] = this.nextAtlasId();
    this.message.set('');
  }

  /** Rows to export: the accumulated sheet, or the current form if none added. */
  private exportRows(): Record<string, string>[] {
    if (this.rows().length > 0) return this.rows();
    if (this.entry['AtlasID']?.trim()) return [{ ...this.entry }];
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
      this.message.set('Fill in at least the Atlas ID, then add a sample or download.');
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

  emailCsv(): void {
    const rows = this.exportRows();
    if (rows.length === 0) {
      this.message.set('Fill in at least the Atlas ID, then add a sample or email.');
      return;
    }
    const csv = this.buildCsv(rows);
    const n = rows.length;
    const subject = `hicVerse sample addition request (${n} sample${n === 1 ? '' : 's'})`;
    const body =
      `Hi,\n\nI would like to request the addition of the following sample${n === 1 ? '' : 's'} to the hicVerse collection.\n\n` +
      `${csv}\n\nThank you.`;
    const href = `mailto:${this.maintainerEmail}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
    window.location.href = href;
  }
}
