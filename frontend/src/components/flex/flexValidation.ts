import { isApiError } from '../../api/client';
import type { FlexField } from '../../api/flex';
import type { Attributes, FlexValue } from '../../api/types';

export type FlexErrors = Record<string, string>;

function isEmpty(v: FlexValue | undefined): boolean {
  return v === undefined || v === null || (typeof v === 'string' && v.trim() === '');
}

function num(v: number | string | null | undefined): number | null {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/** Only enabled fields, ordered as the admin configured them. */
export function activeFields(fields: FlexField[]): FlexField[] {
  return fields
    .filter((f) => f.is_enabled !== false)
    .slice()
    .sort((a, b) => a.display_order - b.display_order || a.field_code.localeCompare(b.field_code));
}

/** Client-side mirror of the server DFF validation (type, required, regex, length, min/max, lookup). */
export function validateFlexValue(
  field: FlexField,
  value: FlexValue | undefined,
  lookupCodes?: string[],
): string | null {
  if (isEmpty(value)) return field.is_required ? `${field.label} is required` : null;
  switch (field.data_type) {
    case 'TEXT':
    case 'REFERENCE': {
      const s = String(value);
      if (field.max_length && s.length > field.max_length) {
        return `${field.label} must be at most ${field.max_length} characters`;
      }
      if (field.regex) {
        let re: RegExp | null = null;
        try {
          re = new RegExp(field.regex);
        } catch {
          re = null; // invalid pattern: leave it to the server
        }
        if (re && !re.test(s)) return `${field.label} has an invalid format`;
      }
      return null;
    }
    case 'NUMBER': {
      const n = num(value as number | string);
      if (n === null) return `${field.label} must be a number`;
      const min = num(field.min_value);
      const max = num(field.max_value);
      if (min !== null && n < min) return `${field.label} must be at least ${min}`;
      if (max !== null && n > max) return `${field.label} must be at most ${max}`;
      return null;
    }
    case 'DATE':
      return /^\d{4}-\d{2}-\d{2}$/.test(String(value)) ? null : `${field.label} must be a date (YYYY-MM-DD)`;
    case 'BOOLEAN':
      return typeof value === 'boolean' ? null : `${field.label} must be yes or no`;
    case 'LOOKUP':
      if (lookupCodes && lookupCodes.length > 0 && !lookupCodes.includes(String(value))) {
        return `${field.label} is not a valid value`;
      }
      return null;
    default:
      return null;
  }
}

export function validateFlexValues(fields: FlexField[], values: Attributes | undefined): FlexErrors {
  const errors: FlexErrors = {};
  for (const f of activeFields(fields)) {
    const lookupCodes = f.lookup_values?.map((v) => v.code);
    const msg = validateFlexValue(f, values?.[f.field_code], lookupCodes);
    if (msg) errors[f.field_code] = msg;
  }
  return errors;
}

/**
 * Extracts per-field messages from a `422 DFF_INVALID` error.
 * Accepted detail shapes (contract only says "per-field details"):
 *   {fields: {code: msg}} | {fields: [{field, message}]} | {code: msg} | {errors: [...]}
 * Keys may be paths such as `lines[0].attributes.cost_center` or `lines.0.attributes.cost_center`;
 * pass `prefix` (e.g. `lines[0]`) to get only that scope with the bare field_code as key.
 */
export function dffErrorsFromError(err: unknown, prefix?: string): FlexErrors {
  if (!isApiError(err)) return {};
  // Journal lines: backend sends 422 INVALID_LINES with details.lines = {"<1-based line_no>": {code, message, details}};
  // a line DFF failure has code DFF_INVALID and details.fields = {field_code: message}.
  if (err.code === 'INVALID_LINES') {
    const m = prefix ? /^lines\[(\d+)\]$/.exec(prefix) : null;
    const lines = err.details.lines;
    if (!m || !lines || typeof lines !== 'object') return {};
    const entry = (lines as Record<string, unknown>)[String(Number(m[1]) + 1)];
    if (!entry || typeof entry !== 'object') return {};
    const e = entry as { code?: unknown; details?: { fields?: unknown } };
    if (e.code !== 'DFF_INVALID' || !e.details?.fields || typeof e.details.fields !== 'object') return {};
    const out: FlexErrors = {};
    for (const [k, v] of Object.entries(e.details.fields as Record<string, unknown>)) out[k] = typeof v === 'string' ? v : 'Invalid value';
    return out;
  }
  if (err.code !== 'DFF_INVALID') return {};
  const raw: unknown = err.details.fields ?? err.details.errors ?? err.details;
  const flat: FlexErrors = {};
  const put = (k: unknown, m: unknown) => {
    if (typeof k !== 'string') return;
    const text = Array.isArray(m) ? m.map(String).join('; ') : typeof m === 'string' ? m : 'Invalid value';
    flat[k] = text;
  };
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (item && typeof item === 'object') {
        const o = item as Record<string, unknown>;
        put(o.field ?? o.field_code ?? o.path ?? o.loc, o.message ?? o.msg);
      }
    }
  } else if (raw && typeof raw === 'object') {
    for (const [k, m] of Object.entries(raw as Record<string, unknown>)) put(k, m);
  }
  const out: FlexErrors = {};
  for (const [key, msg] of Object.entries(flat)) {
    const norm = key.replace(/\[(\d+)\]/g, '.$1').replace(/^attributes\./, '');
    if (prefix === undefined) {
      if (!norm.includes('.')) out[norm] = msg;
      continue;
    }
    const p = prefix.replace(/\[(\d+)\]/g, '.$1');
    if (norm.startsWith(`${p}.`)) {
      const rest = norm.slice(p.length + 1).replace(/^attributes\./, '');
      if (!rest.includes('.')) out[rest] = msg;
    }
  }
  return out;
}
