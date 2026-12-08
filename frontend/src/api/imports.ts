import { http } from './client';
import type { ISODateTime, Page, UUID } from './types';

export interface ImportColumn {
  name: string;
  type: string;
  required?: boolean;
}

export interface ImportTemplate {
  code: string;
  target_entity: string;
  columns: ImportColumn[];
  privilege_code: string;
}

export type ImportMode = 'VALIDATE' | 'LOAD';
export type ImportJobStatus = 'QUEUED' | 'VALIDATING' | 'VALIDATED' | 'LOADING' | 'COMPLETED' | 'FAILED';

export interface ImportJob {
  id: UUID;
  template_code: string;
  file_name: string;
  mode: ImportMode;
  status: ImportJobStatus;
  total_rows: number;
  ok_rows: number;
  error_rows: number;
  created_at: ISODateTime;
  finished_at: ISODateTime | null;
}

export interface ImportRowError {
  column?: string;
  field?: string;
  message: string;
}

export interface ImportRow {
  row_no: number;
  data: Record<string, unknown>;
  status: 'OK' | 'ERROR' | 'LOADED';
  errors: ImportRowError[] | Record<string, string> | null;
}

export const importApi = {
  templates: () => http.get<Page<ImportTemplate>>('/imports/templates', { limit: 200 }),
  templateFile: (code: string) => http.blob(`/imports/templates/${encodeURIComponent(code)}/file`),
  start: (template_code: string, mode: ImportMode, file: File) => {
    const fd = new FormData();
    fd.append('template_code', template_code);
    fd.append('mode', mode);
    fd.append('file', file);
    return http.post<ImportJob>('/imports', fd);
  },
  job: (id: UUID) => http.get<ImportJob>(`/imports/${id}`),
  rows: (id: UUID, status?: 'ERROR' | 'OK' | 'LOADED') =>
    http.get<Page<ImportRow>>(`/imports/${id}/rows`, { status, limit: 500 }),
};
