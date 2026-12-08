import { useState } from 'react';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import type { FlexField } from '../../api/flex';
import type { Attributes } from '../../api/types';
import { jsonResponse, renderWithQuery } from '../../test/utils';
import { DynamicFlexFields } from './DynamicFlexFields';
import { dffErrorsFromError, validateFlexValues } from './flexValidation';

const base = { context_code: 'GLOBAL', is_required: false, display_order: 0, is_enabled: true } as const;
const FIELDS: FlexField[] = [
  { ...base, id: '1', field_code: 'project_code', label: 'Project code', data_type: 'TEXT', is_required: true, regex: '^PRJ-\\d+$', max_length: 10, display_order: 1 },
  { ...base, id: '2', field_code: 'headcount', label: 'Headcount', data_type: 'NUMBER', min_value: 1, max_value: '100', display_order: 2 },
  { ...base, id: '3', field_code: 'due_date', label: 'Due date', data_type: 'DATE', display_order: 3 },
  { ...base, id: '4', field_code: 'is_capex', label: 'Capex', data_type: 'BOOLEAN', display_order: 4 },
  {
    ...base, id: '5', field_code: 'region', label: 'Region', data_type: 'LOOKUP', display_order: 5, is_required: true,
    lookup_values: [{ code: 'EG', meaning: 'Egypt' }, { code: 'SA', meaning: 'Saudi Arabia' }],
  },
  { ...base, id: '6', field_code: 'vendor_ref', label: 'Vendor', data_type: 'REFERENCE', ref_entity: 'ap.supplier', display_order: 6 },
  { ...base, id: '7', field_code: 'old_field', label: 'Old field', data_type: 'TEXT', is_enabled: false, display_order: 7 },
];

function mockFields(fields: FlexField[] = FIELDS) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(async () => jsonResponse({ items: fields, total: fields.length }));
}

function Harness(props: { initial?: Attributes; showAllErrors?: boolean; serverErrors?: Record<string, string>; onValue?: (a: Attributes) => void }) {
  const [v, setV] = useState<Attributes>(props.initial ?? {});
  return (
    <DynamicFlexFields
      entityCode="gl.journal_header"
      contextCode="ACCRUAL"
      value={v}
      onChange={(a) => { setV(a); props.onValue?.(a); }}
      showAllErrors={props.showAllErrors}
      serverErrors={props.serverErrors}
    />
  );
}

afterEach(() => vi.restoreAllMocks());

describe('DynamicFlexFields', () => {
  it('fetches definitions for the entity and context', async () => {
    const spy = mockFields();
    renderWithQuery(<Harness />);
    await screen.findByLabelText('Project code');
    const url = String(spy.mock.calls[0][0]);
    expect(url).toContain('/api/v1/flex/fields?');
    expect(url).toContain('entity_code=gl.journal_header');
    expect(url).toContain('context_code=ACCRUAL');
  });

  it('renders the right control for each data type and hides disabled fields', async () => {
    mockFields();
    renderWithQuery(<Harness />);
    expect(await screen.findByRole('textbox', { name: 'Project code' })).toBeInTheDocument();
    expect(screen.getByRole('spinbutton', { name: 'Headcount' })).toBeInTheDocument();
    // DatePicker renders a text input with a date placeholder
    expect(screen.getByLabelText('Due date')).toHaveAttribute('placeholder', 'Select date');
    expect(screen.getByRole('checkbox', { name: 'Capex' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Region' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Vendor' })).toHaveAttribute('placeholder', 'ap.supplier id or code');
    expect(screen.queryByLabelText('Old field')).not.toBeInTheDocument();
  });

  it('shows lookup values as select options', async () => {
    mockFields();
    renderWithQuery(<Harness />);
    const select = await screen.findByRole('combobox', { name: 'Region' });
    fireEvent.mouseDown(select);
    expect(await screen.findByText('Saudi Arabia')).toBeInTheDocument();
  });

  it('reports values through onChange keyed by field_code', async () => {
    mockFields();
    const onValue = vi.fn();
    renderWithQuery(<Harness onValue={onValue} />);
    fireEvent.change(await screen.findByRole('textbox', { name: 'Project code' }), { target: { value: 'PRJ-7' } });
    expect(onValue).toHaveBeenLastCalledWith({ project_code: 'PRJ-7' });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Capex' }));
    expect(onValue).toHaveBeenLastCalledWith({ project_code: 'PRJ-7', is_capex: true });
  });

  it('shows required errors when showAllErrors is set', async () => {
    mockFields();
    renderWithQuery(<Harness showAllErrors />);
    expect(await screen.findByText('Project code is required')).toBeInTheDocument();
    expect(screen.getByText('Region is required')).toBeInTheDocument();
    expect(screen.queryByText(/Headcount/, { selector: '.ant-form-item-explain-error' })).not.toBeInTheDocument();
  });

  it('validates required on blur and regex as the user types', async () => {
    mockFields();
    renderWithQuery(<Harness />);
    const input = await screen.findByRole('textbox', { name: 'Project code' });
    expect(screen.queryByText('Project code is required')).not.toBeInTheDocument();
    fireEvent.blur(input);
    expect(await screen.findByText('Project code is required')).toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'ABC' } });
    expect(await screen.findByText('Project code has an invalid format')).toBeInTheDocument();
    fireEvent.change(input, { target: { value: 'PRJ-12' } });
    await waitFor(() => expect(screen.queryByText(/Project code (is required|has an invalid format)/)).not.toBeInTheDocument());
  });

  it('shows server DFF_INVALID details on the matching field', async () => {
    mockFields();
    const err = new ApiError(422, 'DFF_INVALID', 'Invalid attributes', { fields: { region: 'Region is disabled' } });
    renderWithQuery(<Harness initial={{ project_code: 'PRJ-1', region: 'EG' }} serverErrors={dffErrorsFromError(err)} />);
    expect(await screen.findByText('Region is disabled')).toBeInTheDocument();
  });

  it('renders nothing when the entity has no fields', async () => {
    const spy = mockFields([]);
    const { container } = renderWithQuery(<Harness />);
    await waitFor(() => expect(spy).toHaveBeenCalled());
    await waitFor(() => expect(container.querySelector('.ant-skeleton')).toBeNull());
    expect(container.querySelector('[data-testid="dff-gl.journal_header"]')).toBeNull();
  });
});

describe('validateFlexValues', () => {
  it('applies required, regex, max_length, min/max and lookup rules', () => {
    expect(validateFlexValues(FIELDS, {})).toEqual({ project_code: 'Project code is required', region: 'Region is required' });
    const errs = validateFlexValues(FIELDS, { project_code: 'PRJ-1234567890', headcount: 0, region: 'XX', due_date: '12/01/2026' });
    expect(errs.project_code).toMatch(/at most 10/);
    expect(errs.headcount).toBe('Headcount must be at least 1');
    expect(errs.region).toBe('Region is not a valid value');
    expect(errs.due_date).toMatch(/must be a date/);
    expect(validateFlexValues(FIELDS, { project_code: 'PRJ-1', headcount: 101, region: 'EG' })).toEqual({ headcount: 'Headcount must be at most 100' });
    expect(validateFlexValues(FIELDS, { project_code: 'PRJ-1', region: 'SA', is_capex: false, due_date: '2026-12-01' })).toEqual({});
  });
});

describe('dffErrorsFromError', () => {
  it('supports flat, nested and array detail shapes and line prefixes', () => {
    const flat = new ApiError(422, 'DFF_INVALID', 'x', { region: 'bad' });
    expect(dffErrorsFromError(flat)).toEqual({ region: 'bad' });
    const arr = new ApiError(422, 'DFF_INVALID', 'x', { errors: [{ field: 'lines[1].attributes.cost_center', message: 'Required' }, { field: 'region', message: 'bad' }] });
    expect(dffErrorsFromError(arr, 'lines[1]')).toEqual({ cost_center: 'Required' });
    expect(dffErrorsFromError(arr)).toEqual({ region: 'bad' });
    expect(dffErrorsFromError(new ApiError(409, 'STALE_ROW', 'x'))).toEqual({});
  });
});
