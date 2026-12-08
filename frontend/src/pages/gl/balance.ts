import { round2 } from '../../utils/format';

export interface AmountLine {
  entered_dr: number | null | undefined;
  entered_cr: number | null | undefined;
}

export interface JournalTotals {
  dr: number;
  cr: number;
  /** dr - cr, rounded to cents. */
  difference: number;
  balanced: boolean;
}

export function computeTotals(lines: AmountLine[]): JournalTotals {
  let dr = 0;
  let cr = 0;
  for (const l of lines) {
    dr += Number(l.entered_dr) || 0;
    cr += Number(l.entered_cr) || 0;
  }
  dr = round2(dr);
  cr = round2(cr);
  const difference = round2(dr - cr);
  return { dr, cr, difference, balanced: difference === 0 && dr > 0 };
}
