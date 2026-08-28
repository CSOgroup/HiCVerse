/**
 * Genomic coordinate entry in bp, kbp or Mbp.
 *
 * Coordinates are *stored and sent* in bp everywhere — the API takes bp, and the bin
 * tables are in bp — so the unit is presentation only. These helpers convert at the
 * input boundary and nothing downstream changes.
 *
 * kbp is the default because it is the scale the entry fields are actually used at:
 * typing 31200 for a 31.2 Mbp locus is where the digit-counting mistakes come from,
 * and both supported Hi-C resolutions (10 kbp, 50 kbp) are themselves kbp-scaled.
 */

export type CoordUnit = 'bp' | 'kbp' | 'Mbp';

export const COORD_UNITS: readonly CoordUnit[] = ['bp', 'kbp', 'Mbp'] as const;

export const DEFAULT_COORD_UNIT: CoordUnit = 'kbp';

const FACTOR: Record<CoordUnit, number> = {
  bp: 1,
  kbp: 1_000,
  Mbp: 1_000_000,
};

/** Display value -> bp. Rounded, because bp are integers and 1.0005 Mbp is not. */
export function toBp(value: number | null, unit: CoordUnit): number | null {
  if (value === null || value === undefined || Number.isNaN(value)) return null;
  return Math.round(value * FACTOR[unit]);
}

/** bp -> display value.
 *
 * Trailing zeros are dropped rather than padded to a fixed precision: at Mbp a 10 kbp
 * bin boundary is 0.01, and forcing three decimals on every field turns a tidy 31.2
 * into 31.200. Six decimals is enough to represent any bp value exactly at Mbp scale
 * (1 bp = 0.000001 Mbp), so this round-trips without loss.
 */
export function fromBp(bp: number | null, unit: CoordUnit): number | null {
  if (bp === null || bp === undefined || Number.isNaN(bp)) return null;
  return Number((bp / FACTOR[unit]).toFixed(6));
}

/** Step for a number input, so arrow keys move by one whole unit rather than 1 bp. */
export function stepFor(unit: CoordUnit): number {
  return unit === 'bp' ? 1 : unit === 'kbp' ? 0.1 : 0.001;
}
