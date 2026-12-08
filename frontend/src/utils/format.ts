import dayjs from 'dayjs';

const moneyFmt = new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Formats an amount with exactly two decimals; empty for null/undefined. */
export function formatMoney(v: number | string | null | undefined): string {
  if (v === null || v === undefined || v === '') return '';
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) ? moneyFmt.format(n) : '';
}

/** Rounds to cents to avoid floating point drift in running totals. */
export function round2(n: number): number {
  return Math.round((n + Number.EPSILON) * 100) / 100;
}

export const ISO_DATE = 'YYYY-MM-DD';

/** dayjs -> `YYYY-MM-DD` for the API. */
export function toIsoDate(d: dayjs.Dayjs | null | undefined): string | null {
  return d && d.isValid() ? d.format(ISO_DATE) : null;
}

export function fromIsoDate(s: string | null | undefined): dayjs.Dayjs | null {
  if (!s) return null;
  const d = dayjs(s, ISO_DATE);
  return d.isValid() ? d : null;
}

export function formatDateTime(s: string | null | undefined): string {
  if (!s) return '';
  const d = dayjs(s);
  return d.isValid() ? d.format('YYYY-MM-DD HH:mm') : s;
}
