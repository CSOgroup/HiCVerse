/**
 * Rows for the home-page star plot, and what they are grouped by.
 *
 * Normally samples are grouped by `clusters` (compartment clusters of the companion paper).
 * Under the download embargo the API withholds that column, so the plot falls back to grouping
 * by AtlasCellLineage — also used when an older API has no clusters at all.
 */
export type UniverseRow = {
  AtlasID: string;
  AtlasEntry: string;
  AtlasCellType: string;
  /** group key: the cluster number as text, or the lineage name */
  group: string;
  /** what the tooltip shows for the group, e.g. "Cluster 7" or "Lymphoid" */
  groupLabel: string;
};

export type UniverseGrouping = 'clusters' | 'lineage';

const present = (v: unknown) => v !== null && v !== undefined && v !== '';

export function universeGrouping(data: any[], embargo: boolean): UniverseGrouping {
  if (embargo) return 'lineage';
  return data.some(r => present(r?.clusters) && Number.isFinite(Number(r.clusters))) ? 'clusters' : 'lineage';
}

export function universeRows(data: any[], grouping: UniverseGrouping): UniverseRow[] {
  const base = (row: any) => ({
    AtlasID: row.AtlasID ?? '',
    AtlasEntry: row.AtlasEntry ?? row.AtlasID ?? '',
    AtlasCellType: row.AtlasCellType ?? '',
  });
  if (grouping === 'clusters') {
    return data
      .filter(r => present(r.clusters) && Number.isFinite(Number(r.clusters)))
      .map(r => ({ ...base(r), group: String(Number(r.clusters)), groupLabel: `Cluster ${Number(r.clusters)}` }));
  }
  return data
    .filter(r => present(r.AtlasCellLineage))
    .map(r => ({ ...base(r), group: String(r.AtlasCellLineage), groupLabel: String(r.AtlasCellLineage) }));
}

/** Group order around the orbit: clusters by number; lineages interleaved largest, smallest,
 *  second largest, … so the two big lineages are not drawn side by side on top of each other. */
export function orderGroups<T>(groups: [string, T[]][], grouping: UniverseGrouping): [string, T[]][] {
  if (grouping === 'clusters') return [...groups].sort((a, b) => Number(a[0]) - Number(b[0]));
  const bySize = [...groups].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
  const out: [string, T[]][] = [];
  for (let i = 0, j = bySize.length - 1; i <= j; i++, j--) {
    out.push(bySize[i]);
    if (i !== j) out.push(bySize[j]);
  }
  return out;
}
