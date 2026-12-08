import { http } from './client';
import type { ISODateTime, Page, UUID } from './types';

export interface ApiClient {
  id: UUID;
  name: string;
  run_as_user_id: UUID;
  is_enabled: boolean;
  rate_limit_per_min: number;
  allowed_ips: string[] | null;
  created_at: ISODateTime;
  keys?: ApiKey[];
}

export interface ApiKey {
  id: UUID;
  key_prefix: string;
  scopes: string[];
  expires_at: ISODateTime | null;
  revoked_at: ISODateTime | null;
  last_used_at: ISODateTime | null;
  created_at: ISODateTime;
}

export interface Webhook {
  id: UUID;
  client_id: UUID | null;
  event_code: string;
  target_url: string;
  is_enabled: boolean;
}

export const apiHubApi = {
  clients: () => http.get<Page<ApiClient>>('/api-hub/clients', { limit: 200 }),
  createClient: (body: { name: string; run_as_user_id: UUID; rate_limit_per_min?: number; allowed_ips?: string[] }) =>
    http.post<ApiClient>('/api-hub/clients', body),
  createKey: (clientId: UUID, body: { scopes?: string[]; expires_at?: string | null }) =>
    http.post<{ key: string; id?: UUID; key_prefix?: string }>(`/api-hub/clients/${clientId}/keys`, body),
  revokeKey: (keyId: UUID) => http.del<void>(`/api-hub/keys/${keyId}`),
  webhooks: () => http.get<Page<Webhook>>('/api-hub/webhooks', { limit: 200 }),
  /** The server generates the signing secret and returns it once (`secret`). */
  createWebhook: (body: { client_id?: UUID | null; event_code: string; target_url: string }) =>
    http.post<Webhook & { secret: string }>('/api-hub/webhooks', body),
};
