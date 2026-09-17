/**
 * The chromosomes the query API accepts — mirrors `QUERY_CHROMOSOMES` in
 * chromapi/config.py, which the backend asserts against its bin tables at startup and
 * serves at GET /api/v1/bins/chromosomes.
 *
 * chrY and chrM are deliberately absent. They exist in the mcools (HiGlass still shows
 * them, and higlass-viewer.ts keeps its own chromosome table for that reason) but were
 * excluded from every derived store: chrY is empty for the female half of the collection,
 * chrM is a 16 kb circle no bin table represents. Offering them in a query dropdown
 * produced a blank chart with no explanation; now the backend 400s them, so no dropdown
 * that feeds a query should list them.
 */
export const QUERY_CHROMOSOMES: readonly string[] = [
  'chr1','chr2','chr3','chr4','chr5','chr6','chr7','chr8','chr9','chr10',
  'chr11','chr12','chr13','chr14','chr15','chr16','chr17','chr18','chr19',
  'chr20','chr21','chr22','chrX',
];
