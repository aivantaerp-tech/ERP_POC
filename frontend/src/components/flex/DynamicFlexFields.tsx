import { useEffect, useMemo, useState } from 'react';
import { Alert, Checkbox, Col, DatePicker, Form, Input, InputNumber, Row, Select, Skeleton, Switch } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { errorMessage } from '../../api/client';
import { flexApi, itemsOf } from '../../api/flex';
import type { FlexField, LookupOption } from '../../api/flex';
import type { Attributes, FlexValue } from '../../api/types';
import { fromIsoDate, toIsoDate } from '../../utils/format';
import { useFlexFields } from './useFlexFields';
import { validateFlexValue } from './flexValidation';
import type { FlexErrors } from './flexValidation';

export interface DynamicFlexFieldsProps {
  /** e.g. `gl.journal_header`, `gl.journal_line`, `fnd.organization`. */
  entityCode: string;
  /** Value of the entity's context column (e.g. category_code); GLOBAL fields always show. */
  contextCode?: string | null;
  value: Attributes | undefined;
  onChange: (next: Attributes) => void;
  /** Server-side errors keyed by field_code (see dffErrorsFromError). */
  serverErrors?: FlexErrors;
  /** Show client validation on every field, not just touched ones (set after a submit attempt). */
  showAllErrors?: boolean;
  disabled?: boolean;
  /** Grid columns per row (default 2). */
  columns?: 1 | 2 | 3 | 4;
  /** Fill `default_value` for empty fields on first render (for new records). */
  applyDefaults?: boolean;
  /** Optional title shown above the fields (only when at least one field exists). */
  title?: string;
}

function coerceDefault(f: FlexField): FlexValue | undefined {
  const d = f.default_value;
  if (d === null || d === undefined || d === '') return undefined;
  switch (f.data_type) {
    case 'NUMBER': {
      const n = Number(d);
      return Number.isFinite(n) ? n : undefined;
    }
    case 'BOOLEAN':
      return d === 'true' || d === 'Y' || d === '1';
    default:
      return d;
  }
}

function useLookupOptions(field: FlexField) {
  const embedded = field.lookup_values ?? null;
  const code = field.lookup_type_code ?? null;
  const q = useQuery({
    queryKey: ['lookups', code, 'values'],
    queryFn: () => flexApi.lookupValues(code ?? ''),
    select: (d): LookupOption[] => itemsOf(d),
    enabled: field.data_type === 'LOOKUP' && !embedded && !!code,
    staleTime: 5 * 60_000,
  });
  const options = (embedded ?? q.data ?? []).filter((o) => o.is_enabled !== false);
  return { options, loading: q.isLoading && q.fetchStatus !== 'idle' };
}

interface FieldInputProps {
  field: FlexField;
  value: FlexValue | undefined;
  onChange: (v: FlexValue) => void;
  onBlur: () => void;
  disabled?: boolean;
  invalid: boolean;
}

function LookupInput({ field, value, onChange, onBlur, disabled, invalid }: FieldInputProps) {
  const { options, loading } = useLookupOptions(field);
  return (
    <Select<string>
      id={`dff-${field.field_code}`}
      aria-label={field.label}
      allowClear={!field.is_required}
      showSearch
      optionFilterProp="label"
      loading={loading}
      disabled={disabled}
      status={invalid ? 'error' : undefined}
      value={value === null || value === undefined ? undefined : String(value)}
      onChange={(v) => onChange(v ?? null)}
      onBlur={onBlur}
      options={options.map((o) => ({ value: o.code, label: o.meaning }))}
      placeholder="Select…"
    />
  );
}

/** Renders the AntD control that matches the field's data_type. */
export function FlexFieldInput(props: FieldInputProps) {
  const { field, value, onChange, onBlur, disabled, invalid } = props;
  const id = `dff-${field.field_code}`;
  const status = invalid ? 'error' : undefined;
  switch (field.data_type) {
    case 'NUMBER': {
      const min = field.min_value !== null && field.min_value !== undefined ? Number(field.min_value) : undefined;
      const max = field.max_value !== null && field.max_value !== undefined ? Number(field.max_value) : undefined;
      return (
        <InputNumber<number>
          id={id}
          aria-label={field.label}
          style={{ width: '100%' }}
          disabled={disabled}
          status={status}
          min={min}
          max={max}
          value={typeof value === 'number' ? value : value === null || value === undefined || value === '' ? null : Number(value)}
          onChange={(v) => onChange(v ?? null)}
          onBlur={onBlur}
        />
      );
    }
    case 'DATE':
      return (
        <DatePicker
          id={id}
          aria-label={field.label}
          style={{ width: '100%' }}
          disabled={disabled}
          status={status}
          value={typeof value === 'string' ? fromIsoDate(value) : null}
          onChange={(d) => onChange(toIsoDate(d))}
          onBlur={onBlur}
        />
      );
    case 'BOOLEAN':
      return field.is_required ? (
        <Switch
          id={id}
          aria-label={field.label}
          disabled={disabled}
          checked={value === true}
          onChange={(c) => {
            onChange(c);
            onBlur();
          }}
        />
      ) : (
        <Checkbox
          id={id}
          aria-label={field.label}
          disabled={disabled}
          checked={value === true}
          onChange={(e) => {
            onChange(e.target.checked);
            onBlur();
          }}
        />
      );
    case 'LOOKUP':
      return <LookupInput {...props} />;
    case 'REFERENCE':
      return (
        <Input
          id={id}
          aria-label={field.label}
          disabled={disabled}
          status={status}
          placeholder={field.ref_entity ? `${field.ref_entity} id or code` : undefined}
          value={value === null || value === undefined ? '' : String(value)}
          onChange={(e) => onChange(e.target.value === '' ? null : e.target.value)}
          onBlur={onBlur}
        />
      );
    case 'TEXT':
    default:
      return (
        <Input
          id={id}
          aria-label={field.label}
          disabled={disabled}
          status={status}
          maxLength={field.max_length ?? undefined}
          value={value === null || value === undefined ? '' : String(value)}
          onChange={(e) => onChange(e.target.value === '' ? null : e.target.value)}
          onBlur={onBlur}
        />
      );
  }
}

/**
 * Descriptive flexfield renderer: fetches `/flex/fields` for the entity (+context) and renders one
 * control per enabled field, so fields an admin adds at runtime appear without a code change.
 * Controlled: `value` is the entity's `attributes` object.
 */
export function DynamicFlexFields({
  entityCode,
  contextCode,
  value,
  onChange,
  serverErrors,
  showAllErrors = false,
  disabled = false,
  columns = 2,
  applyDefaults = false,
  title,
}: DynamicFlexFieldsProps) {
  const { fields, isLoading, error } = useFlexFields(entityCode, contextCode);
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const values = useMemo(() => value ?? {}, [value]);

  useEffect(() => {
    if (!applyDefaults || fields.length === 0) return;
    const patch: Attributes = {};
    for (const f of fields) {
      if (values[f.field_code] === undefined) {
        const d = coerceDefault(f);
        if (d !== undefined) patch[f.field_code] = d;
      }
    }
    if (Object.keys(patch).length > 0) onChange({ ...values, ...patch });
    // Only when the field set changes; values/onChange intentionally excluded to avoid loops.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applyDefaults, fields]);

  if (isLoading) return <Skeleton active title={false} paragraph={{ rows: 2 }} />;
  if (error) return <Alert type="warning" showIcon message={`Additional fields unavailable: ${errorMessage(error)}`} />;
  if (fields.length === 0) return null;

  const span = 24 / columns;
  return (
    <div data-testid={`dff-${entityCode}`}>
      {title && <div style={{ fontWeight: 600, marginBottom: 8 }}>{title}</div>}
      <Row gutter={16}>
        {fields.map((f) => {
          const v = values[f.field_code];
          const lookupCodes = f.lookup_values?.map((o) => o.code);
          const clientErr = touched[f.field_code] || showAllErrors ? validateFlexValue(f, v, lookupCodes) : null;
          const serverErr = serverErrors?.[f.field_code];
          const err = clientErr ?? serverErr ?? null;
          return (
            <Col key={`${f.context_code}:${f.field_code}`} xs={24} md={span}>
              <Form.Item
                label={f.label}
                htmlFor={`dff-${f.field_code}`}
                required={f.is_required}
                validateStatus={err ? 'error' : undefined}
                help={err ?? undefined}
                layout="vertical"
              >
                <FlexFieldInput
                  field={f}
                  value={v}
                  disabled={disabled}
                  invalid={!!err}
                  onChange={(nv) => onChange({ ...values, [f.field_code]: nv })}
                  onBlur={() => setTouched((t) => (t[f.field_code] ? t : { ...t, [f.field_code]: true }))}
                />
              </Form.Item>
            </Col>
          );
        })}
      </Row>
    </div>
  );
}
