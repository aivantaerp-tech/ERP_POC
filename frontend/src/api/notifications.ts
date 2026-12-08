import { http } from './client';
import type { ISODateTime, Page, UUID } from './types';

export interface InboxMessage {
  id: UUID;
  subject: string | null;
  body: string;
  entity_code: string | null;
  entity_id: UUID | null;
  status: 'PENDING' | 'SENDING' | 'SENT' | 'FAILED' | 'READ';
  created_at: ISODateTime;
  read_at: ISODateTime | null;
}

/** Inbox filter is `unread_only=true` (backend CONTRACT_NOTES); returns `{items,total}`. */
export const ntfApi = {
  inbox: ({ unread, ...p }: { unread?: boolean; limit?: number; offset?: number } = {}) =>
    http.get<Page<InboxMessage>>('/notifications/inbox', { limit: 50, ...p, unread_only: unread || undefined }),
  markRead: (id: UUID) => http.post<void>(`/notifications/${id}/read`, undefined, { responseType: 'none' }),
};
