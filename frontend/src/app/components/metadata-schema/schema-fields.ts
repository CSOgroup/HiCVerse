/**
 * What the atlas records, how it is grouped, and which columns are worth counting.
 *
 * The field taxonomy is stated in four independent places today — the About roadmap, the
 * collection-overview chip selector, the Browse column panel, and the submission form —
 * and they have drifted: different group boundaries, different field sets, `AssayType`
 * in one and `Assay` in another. This is meant to become the one that documents the
 * schema. It deliberately does NOT try to absorb the other two behavioural lists:
 * Browse's `columns` decides table layout, and the backend's CURATION_COLUMNS is a
 * positional row layout whose drift already caused a real bug.
 */

export type FieldGroupName =
  | 'Biological'
  | 'Disease'
  | 'Provenance'
  | 'Assay'
  | 'Perturbation'
  | 'Contact measurements'
  | 'Files'
  | 'Clusters';

export const FIELD_GROUPS: { name: FieldGroupName; blurb: string; fields: string[] }[] = [
  {
    name: 'Biological',
    blurb: 'What the sample is. Filled in order — each level narrows the one above.',
    fields: [
      'AtlasSampleGroup', 'AtlasSampleType', 'AtlasSampleSubtype', 'AtlasGermline',
      'AtlasTissue', 'AtlasCellLineage', 'AtlasCellType', 'AtlasCellSubtype', 'AtlasCellLineName',
    ],
  },
  {
    name: 'Disease',
    blurb: 'Clinical context. CancerType and TCGAcode are only meaningful for cancer samples.',
    fields: ['DiseaseType', 'CancerType', 'TCGAcode'],
  },
  {
    name: 'Provenance',
    blurb: 'Where the data came from and who published it.',
    fields: ['Source', 'LabOfOrigin', 'PaperDOI', 'InputHicData'],
  },
  {
    name: 'Assay',
    blurb: 'How the library was made.',
    fields: ['Assay', 'RE_type', 'Included_Trans_Contacts'],
  },
  {
    name: 'Perturbation',
    blurb: 'Whether the sample was experimentally perturbed (a genetic modification or a treatment), and what was done. Perturbed samples can be included or left out of any comparison.',
    fields: ['Perturbed', 'GeneticMod', 'Treatment'],
  },
  {
    name: 'Contact measurements',
    blurb: 'Measured on the harmonised map. No pass/fail verdict is attached: what to keep is the user\'s call.',
    fields: ['total_cis_contacts', 'total_long_range_gt20kb', 'short_long_ratio', 'total_trans_contacts'],
  },
  {
    name: 'Files',
    blurb: 'Properties of the .mcool file (from the release file manifest): resolutions, normalisations, and what the default `weight` balancing points to.',
    fields: ['AvailableResolutions', 'Normalizations', 'NormalizationsAllRes', 'weight_points_to',
             'ChromNaming', 'nChromosomes', 'hasChrY', 'hasChrM'],
  },
  {
    name: 'Clusters',
    blurb: 'Samples clustered on their first-release compartment ranks (k = 19, numbered by size); the landing-page star plot.',
    fields: ['clusters'],
  },
];

/**
 * Columns that are never given a value breakdown, whatever their cardinality says.
 *
 * AtlasOrgan is an alias of AtlasTissue kept only so nothing that still reads it breaks;
 * Genome was retired from collection because everything served is hg38 and InputHicData
 * already records the source assembly. Both are still written to the file, and counting
 * them would present retired columns as live vocabulary.
 */
export const RETIRED_FIELDS = new Set(['AtlasOrgan', 'Genome']);

/**
 * Integer columns that are labels, not measurements. `clusters` numbers the UMAP
 * clusters — the values are names that happen to be digits, and averaging them is
 * meaningless, so it gets a value breakdown like any other category.
 */
export const NUMERIC_CATEGORICAL = new Set(['clusters']);

/** A value is a curation refusal to collapse two categories: "Glial+Neural". */
export const MIXED = '+';

export type FieldClass =
  | 'categorical'
  | 'free text'
  | 'identifier'
  | 'numeric'
  | 'retired';

export type FieldSummary = {
  name: string;
  klass: FieldClass;
  /** Distinct non-blank values. */
  distinct: number;
  /** Rows with a value. */
  filled: number;
  /** Rows with no value — blank is a fact about the field, not an error. */
  blank: number;
  /** Values that are mixtures, and how many rows they cover. */
  mixed: string[];
  mixedRows: number;
  /** Value → count, descending. Empty for anything but `categorical`. */
  values: { value: string; count: number }[];
};

/**
 * Decide what a column is from the data rather than from a hand-kept list.
 *
 * A hand-kept list is the thing that drifts — which is the whole reason this component
 * exists. The rule is cardinality plus the ratio of distinct values to filled rows: a
 * category is reused across samples (ratio well below 1), an identifier or a free-text
 * note is not. Measured across the release-2 master this separates cleanly — 30
 * categorical, 4 free text (Treatment 0.83, AtlasCellLineName 0.74), Hyperlink at 0.45
 * with 471 values, and the two identifiers at exactly 1.00.
 */
export function classifyField(name: string, raw: unknown[]): FieldSummary {
  if (RETIRED_FIELDS.has(name)) {
    return blank(name, 'retired');
  }

  const strings: string[] = [];
  let blankRows = 0;
  let sawNonString = false;

  for (const v of raw) {
    if (v === null || v === undefined || v === '') { blankRows++; continue; }
    if (typeof v === 'number') { sawNonString = true; strings.push(String(v)); continue; }
    const s = String(v).trim();
    if (!s) { blankRows++; continue; }
    strings.push(s);
  }

  const counts = new Map<string, number>();
  for (const s of strings) counts.set(s, (counts.get(s) ?? 0) + 1);

  const distinct = counts.size;
  const filled = strings.length;
  const ratio = filled ? distinct / filled : 0;

  let klass: FieldClass;
  if (sawNonString && !NUMERIC_CATEGORICAL.has(name)) klass = 'numeric';
  // >= 2: a single filled row trivially has distinct === filled, and a nearly-empty
  // note is not an identifier.
  else if (filled >= 2 && distinct === filled) klass = 'identifier';
  else if (ratio > 0.5) klass = 'free text';
  else if (distinct > 120) klass = 'free text';
  else klass = 'categorical';

  const mixed = [...counts.keys()].filter(v => v.includes(MIXED)).sort();
  const mixedRows = mixed.reduce((n, v) => n + (counts.get(v) ?? 0), 0);

  return {
    name,
    klass,
    distinct,
    filled,
    blank: blankRows,
    mixed,
    mixedRows,
    values: klass === 'categorical'
      ? [...counts.entries()]
          .map(([value, count]) => ({ value, count }))
          .sort((a, b) => b.count - a.count || a.value.localeCompare(b.value))
      : [],
  };
}

function blank(name: string, klass: FieldClass): FieldSummary {
  return { name, klass, distinct: 0, filled: 0, blank: 0, mixed: [], mixedRows: 0, values: [] };
}

/**
 * PaperDOI is not only DOIs: 224 of the 1040 release-2 samples carry a publication
 * status instead — "Reviewed" for ENCODE and 4DN, where the repository record is the
 * citable one, plus "Unpublished" and "Review_pending". Counting it raw reports
 * "Reviewed" as a DOI shared by 194 samples, which is not a fact about any paper.
 */
export const DOI_RE = /^10\.\d{4,9}\/\S+$/;

export function summarisePublication(raw: unknown[]): { label: string; count: number }[] {
  let withDoi = 0;
  const status = new Map<string, number>();
  for (const v of raw) {
    const s = String(v ?? '').trim();
    if (!s) continue;
    if (DOI_RE.test(s)) withDoi++;
    else status.set(s, (status.get(s) ?? 0) + 1);
  }
  return [
    { label: 'With a DOI', count: withDoi },
    ...[...status.entries()]
      .map(([label, count]) => ({ label, count }))
      .sort((a, b) => b.count - a.count),
  ];
}
