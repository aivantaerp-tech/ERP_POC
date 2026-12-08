import { http, pick } from './client';
import type { Page, PageParams, UUID } from './types';

export type FlexDataType = 'TEXT' | 'NUMBER' | 'DATE' | 'BOOLEAN' | 'LOOKUP' | 'REFERENCE';

export interface LookupOption {
  code: string;
  meaning: string;
  is_enabled?: boolean;
}

export interface FlexEntity {
  id: UUID;
  entity_code: string;
  table_name: string;
  context_column: string | null;
  description: string | null;
}

export interface FlexField {
  id: UUID;
  entity_code?: string;
  context_code: string;
  field_code: string;
  label: string;
  data_type: FlexDataType;
  lookup_type_id?: UUID | null;
  /** Code of the lookup type (assumed to be returned alongside lookup_type_id). */
  lookup_type_code?: string | null;
  /** Lookup values embedded in the definition, when the server includes them. */
  lookup_values?: LookupOption[] | null;
  ref_entity?: string | null;
  is_required: boolean;
  max_length?: number | null;
  min_value?: number | string | null;
  max_value?: number | string | null;
  regex?: string | null;
  default_value?: string | null;
  display_order: number;
  is_enabled: boolean;
  is_searchable?: boolean;
}

export type FlexFieldInput = Omit<FlexField, 'id' | 'lookup_values'> & { entity_code: string };

const FIELD_CREATE_KEYS = ['entity_code', 'context_code', 'field_code', 'label', 'data_type', 'lookup_type_code', 'ref_entity',
  'is_required', 'max_length', 'min_value', 'max_value', 'regex', 'default_value', 'display_order', 'is_enabled',
  'is_searchable'] as const;
const FIELD_PATCH_KEYS = ['label', 'is_required', 'max_length', 'min_value', 'max_value', 'regex', 'default_value',
  'display_order', 'is_enabled'] as const;


export interface KffStructure {
  id: UUID;
  kff_code: string;
  code: string;
  name: string;
  delimiter: string;
  is_frozen: boolean;
  segments?: KffSegment[];
}

export interface KffSegment {
  id: UUID;
  structure_id: UUID;
  segment_num: number;
  code: string;
  name: string;
  qualifier: string | null;
  value_length: number;
  is_required: boolean;
}

export type AccountType = 'ASSET' | 'LIABILITY' | 'EQUITY' | 'REVENUE' | 'EXPENSE';

export interface KffSegmentValue {
  id: UUID;
  segment_id: UUID;
  value: string;
  description: string;
  parent_value: string | null;
  is_summary: boolean;
  account_type: AccountType | null;
  allow_posting: boolean;
  is_enabled: boolean;
}

export interface CodeCombination {
  id: UUID;
  structure_id: UUID;
  concatenated: string;
  segments: string[];
  account_type: string | null;
  is_enabled: boolean;
}

export interface LookupType {
  id: UUID;
  code: string;
  name: string;
}

/** Accept either a `{items,total}` page or a bare array. */
export function itemsOf<T>(data: Page<T> | T[] | undefined): T[] {
  if (!data) return [];
  return Array.isArray(data) ? data : data.items;
}

export const flexApi = {
  entities: () => http.get<Page<FlexEntity>>('/flex/entities', { limit: 500 }),
  fields: (entity_code: string, context_code?: string | null, include_disabled = false) =>
    http.get<Page<FlexField> | FlexField[]>('/flex/fields', {
      entity_code,
      context_code: context_code ?? undefined,
      include_disabled: include_disabled || undefined,
      limit: 500,
    }),
  /** POST /flex/fields: LOOKUP fields reference the lookup type by `lookup_type_code` (not id). */
  createField: (body: Partial<FlexFieldInput>) =>
    http.post<FlexField>('/flex/fields', pick(body, FIELD_CREATE_KEYS)),
  /** PATCH accepts only the mutable attributes (backend FieldPatch, extra keys are rejected with 422). */
  updateField: (id: UUID, body: Partial<FlexFieldInput>) =>
    http.patch<FlexField>(`/flex/fields/${id}`, pick(body, FIELD_PATCH_KEYS)),
  deleteField: (id: UUID) => http.del<void>(`/flex/fields/${id}`),

  structures: (p: PageParams & { kff_code?: string } = {}) =>
    http.get<Page<KffStructure>>('/flex/kff/structures', { limit: 200, ...p }),
  createStructure: (body: { kff_code: string; code: string; name: string; delimiter: string }) =>
    http.post<KffStructure>('/flex/kff/structures', body),
  addSegment: (structureId: UUID, body: Omit<KffSegment, 'id' | 'structure_id'>) =>
    http.post<KffSegment>(`/flex/kff/structures/${structureId}/segments`, body),
  segmentValues: (segmentId: UUID, p: PageParams & { q?: string } = {}) =>
    http.get<Page<KffSegmentValue>>(`/flex/kff/segments/${segmentId}/values`, { limit: 500, ...p }),
  addSegmentValue: (segmentId: UUID, body: Partial<KffSegmentValue>) =>
    http.post<KffSegmentValue>(`/flex/kff/segments/${segmentId}/values`, body),
  combination: (structureId: UUID, segments: string[]) =>
    http.post<CodeCombination>(`/flex/kff/structures/${structureId}/combinations`, { segments }),

  lookups: () => http.get<Page<LookupType>>('/lookups', { limit: 500 }),
  lookupValues: (code: string) => http.get<Page<LookupOption> | LookupOption[]>(`/lookups/${encodeURIComponent(code)}/values`, { limit: 500 }),
};
