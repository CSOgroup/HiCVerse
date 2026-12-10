import { orderGroups, universeGrouping, universeRows } from './universe-rows';

const data = [
  { AtlasID: 'SCA1', AtlasEntry: 'e1', AtlasCellType: 'B-cell', AtlasCellLineage: 'Lymphoid', clusters: 7 },
  { AtlasID: 'SCA2', AtlasEntry: 'e2', AtlasCellType: 'T-cell', AtlasCellLineage: 'Lymphoid', clusters: 3 },
  { AtlasID: 'SCA3', AtlasEntry: 'e3', AtlasCellType: 'Hepatocyte', AtlasCellLineage: 'Epithelial', clusters: 7 },
];
const embargoed = data.map(({ clusters, ...rest }) => rest);   // the API omits clusters under the embargo

describe('home star plot grouping', () => {
  it('groups by compartment cluster when clusters are served', () => {
    expect(universeGrouping(data, false)).toBe('clusters');
    const rows = universeRows(data, 'clusters');
    expect(rows.map(r => r.group)).toEqual(['7', '3', '7']);
    expect(rows[0].groupLabel).toBe('Cluster 7');
  });

  it('falls back to lineage under the embargo, with the lineage as tooltip label', () => {
    expect(universeGrouping(data, true)).toBe('lineage');
    expect(universeGrouping(embargoed, false)).toBe('lineage');   // older API / column absent
    const rows = universeRows(embargoed, 'lineage');
    expect(rows.map(r => r.group)).toEqual(['Lymphoid', 'Lymphoid', 'Epithelial']);
    expect(rows.map(r => r.groupLabel)).toEqual(['Lymphoid', 'Lymphoid', 'Epithelial']);
  });

  it('orders clusters by number and lineages by size', () => {
    expect(orderGroups([['7', [1]], ['3', [1, 2]]], 'clusters').map(g => g[0])).toEqual(['3', '7']);
    expect(orderGroups([['Epithelial', [1]], ['Lymphoid', [1, 2]]], 'lineage').map(g => g[0]))
      .toEqual(['Lymphoid', 'Epithelial']);
  });
});
