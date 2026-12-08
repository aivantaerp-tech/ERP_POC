import { http } from './client';
import type { ISODateTime, Page, UUID } from './types';

export type TaskStatus = 'OPEN' | 'APPROVED' | 'REJECTED' | 'DELEGATED' | 'EXPIRED' | 'CANCELLED';
export type InstanceStatus = 'IN_PROGRESS' | 'APPROVED' | 'REJECTED' | 'CANCELLED' | 'ERROR';

export interface WfTask {
  id: UUID;
  instance_id: UUID;
  step_code: string;
  status: TaskStatus;
  assignee_user_id: UUID | null;
  assignee_role_id: UUID | null;
  due_at: ISODateTime | null;
  acted_by: UUID | null;
  acted_at: ISODateTime | null;
  comments: string | null;
  created_at: ISODateTime;
  /** Document being approved (assumed to be included by the server). */
  entity_code?: string;
  entity_id?: UUID;
  /** Snapshot of the document used for routing (backend field `document`, e.g. journal_no, total_dr). */
  document?: Record<string, unknown> | null;
  /** @deprecated older assumption; the backend sends `document`. */
  summary?: Record<string, unknown> | null;
  assignee_role_code?: string | null;
}

export interface WfHistory {
  id: number;
  task_id: UUID | null;
  action: string;
  actor_id: UUID | null;
  actor_name?: string | null;
  comments: string | null;
  occurred_at: ISODateTime;
}

export interface WfInstance {
  id: UUID;
  entity_code: string;
  entity_id: UUID;
  status: InstanceStatus;
  current_step: string | null;
  context: Record<string, unknown>;
  started_at: ISODateTime;
  completed_at: ISODateTime | null;
  tasks: WfTask[];
  history: WfHistory[];
}

export const wfApi = {
  myTasks: (status: TaskStatus = 'OPEN') => http.get<Page<WfTask>>('/wf/tasks/mine', { status, limit: 200 }),
  approve: (id: UUID, comments: string) => http.post<void>(`/wf/tasks/${id}/approve`, { comments }, { responseType: 'none' }),
  reject: (id: UUID, comments: string) => http.post<void>(`/wf/tasks/${id}/reject`, { comments }, { responseType: 'none' }),
  delegate: (id: UUID, user_id: UUID, comments?: string) =>
    http.post<void>(`/wf/tasks/${id}/delegate`, { user_id, comments }, { responseType: 'none' }),
  instance: (id: UUID) => http.get<WfInstance>(`/wf/instances/${id}`),
};
