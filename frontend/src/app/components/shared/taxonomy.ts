/**
 * Curation marks a sample whose material could not be resolved to one category by
 * joining the categories with "+": AtlasCellLineage "Glial+Neural",
 * AtlasCellType "Spermatogenic+Sertoli", and so on.
 *
 * They are honest labels, not a defect — the sample really is a mixture — but they are
 * not lineages or cell types in their own right, so counting them inflates every
 * "how many are represented" figure. Release 2 has 5 such lineages out of 22 and 7 cell
 * types out of 72, which is the difference between claiming 22 lineages and 17.
 *
 * A mixture is still shown, filtered on, and coloured like any other value. It is only
 * excluded from counts of distinct categories.
 */
export const MIXED_CATEGORY_SEPARATOR = '+';

export function isMixedCategory(value: unknown): boolean {
  return typeof value === 'string' && value.includes(MIXED_CATEGORY_SEPARATOR);
}

/** Distinct non-empty values of `field`, excluding mixtures. */
export function countPureCategories<T>(rows: T[], field: keyof T): number {
  const seen = new Set<string>();
  for (const row of rows) {
    const raw = row[field];
    if (typeof raw !== 'string') continue;
    const value = raw.trim();
    if (!value || isMixedCategory(value)) continue;
    seen.add(value);
  }
  return seen.size;
}
