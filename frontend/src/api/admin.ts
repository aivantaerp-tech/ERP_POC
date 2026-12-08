import { http } from './client';
import type { ISODateTime, Page, PageParams, UUID } from './types';

export type UserStatus = 'ACTIVE' | 'LOCKED' | 'DISABLED';

export interface RoleRef {
  id: UUID;
  code: string;
  name: string;
}

export interface AppUser {
  id: UUID;
  username: string;
  email: string;
  display_name: string;
  status: UserStatus;
  must_change_password: boolean;
  locked_until?: ISODateTime | null;
  last_login_at?: ISODateTime | null;
  phone?: string | null;
  locale: string;
  whatsapp_opt_in?: boolean;
  roles?: RoleRef[];
  row_version: number;
}

export interface UserCreate {
  username: string;
  email: string;
  display_name: string;
  phone?: string;
  locale?: string;
  password?: string;
}

export interface UserUpdate {
  email?: string;
  display_name?: string;
  phone?: string;
  locale?: string;
  status?: UserStatus;
  row_version: number;
}

export interface Role {
  id: UUID;
  code: string;
  name: string;
  description?: string | null;
  is_system: boolean;
  privileges?: string[];
}

export interface Privilege {
  code: string;
  module: string;
  description: string;
}

export interface AuditEntry {
  id: number;
  occurred_at: ISODateTime;
  user_id: UUID | null;
  username?: string | null;
  action: string;
  entity_code: string;
  entity_id: string | null;
  old_values: Record<string, unknown> | null;
  new_values: Record<string, unknown> | null;
  ip_address?: string | null;
  request_id?: string | null;
}

export interface AuditFilter extends PageParams {
  entity_code?: string;
  entity_id?: string;
  user_id?: string;
  from?: string;
  to?: string;
}

export const adminApi = {
  listUsers: (p: PageParams & { q?: string } = {}) => http.get<Page<AppUser>>('/admin/users', { ...p }),
  getUser: (id: UUID) => http.get<AppUser>(`/admin/users/${id}`),
  createUser: (body: UserCreate) => http.post<AppUser>('/admin/users', body),
  updateUser: (id: UUID, body: UserUpdate) => http.patch<AppUser>(`/admin/users/${id}`, body),
  lockUser: (id: UUID) => http.post<void>(`/admin/users/${id}/lock`, undefined, { responseType: 'none' }),
  unlockUser: (id: UUID) => http.post<void>(`/admin/users/${id}/unlock`, undefined, { responseType: 'none' }),
  resetPassword: (id: UUID) => http.post<{ temporary_password: string }>(`/admin/users/${id}/reset-password`),
  setUserRoles: (id: UUID, role_ids: UUID[]) =>
    http.put<void>(`/admin/users/${id}/roles`, { role_ids }, { responseType: 'none' }),

  listRoles: (p: PageParams = {}) => http.get<Page<Role>>('/admin/roles', { ...p }),
  getRole: (id: UUID) => http.get<Role>(`/admin/roles/${id}`),
  createRole: (body: { code: string; name: string; description?: string }) => http.post<Role>('/admin/roles', body),
  updateRole: (id: UUID, body: { name?: string; description?: string }) => http.patch<Role>(`/admin/roles/${id}`, body),
  setRolePrivileges: (id: UUID, privilege_codes: string[]) =>
    http.put<void>(`/admin/roles/${id}/privileges`, { privilege_codes }, { responseType: 'none' }),
  listPrivileges: () => http.get<Page<Privilege>>('/admin/privileges', { limit: 500 }),

  audit: (f: AuditFilter) => http.get<Page<AuditEntry>>('/admin/audit', { ...f }),
};
