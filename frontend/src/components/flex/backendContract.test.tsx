/**
 * Tester: feeds error payloads exactly as the real backend returns them (captured from
 * backend/tests/test_contract.py) into the frontend's DFF error parser.
 * `it.fails` marks a known frontend/backend contract mismatch (it turns red once fixed, then flip it to `it`).
 */
import { describe, expect, it } from 'vitest';
import { ApiError } from '../../api/client';
import { dffErrorsFromError } from './flexValidation';

// POST /gl/journals with a bad header attribute -> 422
const headerError = new ApiError(422, 'DFF_INVALID', 'Invalid extra field values', {
  entity_code: 'gl.journal_header',
  context_code: 'ADJUSTMENT',
  fields: { reference_no: 'must be at most 30 characters', zzz: 'unknown field' },
});

// POST /gl/journals with a bad attribute on line 1 -> 422 (backend shape: 1-based line keys, nested details)
const lineError = new ApiError(422, 'INVALID_LINES', 'One or more journal lines are invalid', {
  lines: {
    '1': {
      code: 'DFF_INVALID',
      message: 'Invalid extra field values',
      details: { entity_code: 'gl.journal_line', context_code: null, fields: { ctr_line: 'must be <= 5' } },
    },
  },
});

describe('backend DFF error payloads', () => {
  it('maps header DFF_INVALID details onto header fields', () => {
    expect(dffErrorsFromError(headerError)).toEqual({
      reference_no: 'must be at most 30 characters',
      zzz: 'unknown field',
    });
  });

  it('does not leak header errors onto lines', () => {
    expect(dffErrorsFromError(headerError, 'lines[0]')).toEqual({});
  });

  // Was a contract mismatch (parser only understood DFF_INVALID with "lines[0].attributes.<code>" keys);
  // fixed in flexValidation.ts during the test run - kept as a regression test.
  it('maps line-level DFF errors from INVALID_LINES onto the first line (1-based backend keys)', () => {
    expect(dffErrorsFromError(lineError, 'lines[0]')).toEqual({ ctr_line: 'must be <= 5' });
    expect(dffErrorsFromError(lineError, 'lines[1]')).toEqual({});
    expect(dffErrorsFromError(lineError)).toEqual({});
  });
});
