import { http, pick } from './client';
import type { Attributes, Page, PageParams, UUID } from './types';

export type OrgType = 'LEGAL_ENTITY' | 'BUSINESS_UNIT' | 'OPERATING_UNIT' | 'INVENTORY_ORG' | 'DEPARTMENT' | 'BRANCH';
export const ORG_TYPES: OrgType[] = ['LEGAL_ENTITY', 'BUSINESS_UNIT', 'OPERATING_UNIT', 'INVENTORY_ORG', 'DEPARTMENT', 'BRANCH'];

export interface Organization {
  id: UUID;
  parent_id: UUID | null;
  org_type: OrgType;
  code: string;
  name: string;
  currency_code: string | null;
  country_code: string | null;
  tax_reg_no: string | null;
  is_active: boolean;
  attributes: Attributes;
  row_version: number;
}

const ORG_PATCH_KEYS = ['row_version', 'parent_id', 'name', 'currency_code', 'country_code', 'tax_reg_no', 'is_active',
  'attributes'] as const;

export type OrganizationInput = Omit<Organization, 'id' | 'row_version'> & { row_version?: number };

export const orgApi = {
  list: (p: PageParams = {}) => http.get<Page<Organization>>('/orgs', { limit: 200, ...p }),
  get: (id: UUID) => http.get<Organization>(`/orgs/${id}`),
  create: (body: OrganizationInput) => http.post<Organization>('/orgs', body),
  /** PATCH accepts only mutable attributes (code / org_type are immutable; extra keys -> 422). */
  update: (id: UUID, body: Partial<OrganizationInput> & { row_version: number }) =>
    http.patch<Organization>(`/orgs/${id}`, pick(body, ORG_PATCH_KEYS)),
};
