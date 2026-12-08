/**
 * Typed fetch wrapper for the ERP REST API (contract: docs/api-contract.md).
 *
 * - Base URL from VITE_API_BASE (default `/api/v1`).
 * - Access token lives in memory only; the refresh token is kept in
 *   sessionStorage so a page reload in the same tab can resume the session
 *   (see README "Token storage" for the trade-off).
 * - On 401 the client performs exactly one refresh (single-flight, shared by
 *   concurrent requests) and retries; if that fails the session is cleared and
 *   the registered logout handler runs.
 * - Non-2xx responses are mapped from the error envelope
 *   `{"error":{"code","message","details"}}` to `ApiError`.
 */

export const API_BASE: string = (import.meta.env.VITE_API_BASE ?? '/api/v1').replace(/\/$/, '');

const REFRESH_KEY = 'erp.refresh_token';

export type JsonValue = string | number | boolean | null | JsonValue[] | { [k: string]: JsonValue };
export type ErrorDetails = Record<string, unknown>;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: ErrorDetails;

  constructor(status: number, code: string, message: string, details: ErrorDetails = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function isApiError(e: unknown): e is ApiError {
  return e instanceof ApiError;
}

/** Human-readable message for any thrown value. */
export function errorMessage(e: unknown): string {
  if (isApiError(e)) return e.message || e.code;
  if (e instanceof Error) return e.message;
  return 'Unexpected error';
}

// ---------------------------------------------------------------- tokens
let accessToken: string | null = null;
let onSessionExpired: (() => void) | null = null;

export const tokenStore = {
  getAccess: (): string | null => accessToken,
  getRefresh: (): string | null => {
    try {
      return sessionStorage.getItem(REFRESH_KEY);
    } catch {
      return null;
    }
  },
  set(access: string, refresh: string): void {
    accessToken = access;
    try {
      sessionStorage.setItem(REFRESH_KEY, refresh);
    } catch {
      /* storage unavailable: session will not survive reload */
    }
  },
  clear(): void {
    accessToken = null;
    try {
      sessionStorage.removeItem(REFRESH_KEY);
    } catch {
      /* ignore */
    }
  },
};

export function setSessionExpiredHandler(fn: (() => void) | null): void {
  onSessionExpired = fn;
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  expires_in: number;
}

type RefreshListener = (payload: TokenPair & Record<string, unknown>) => void;
let refreshListener: RefreshListener | null = null;
/** Lets the auth context pick up the refreshed user object. */
export function setRefreshListener(fn: RefreshListener | null): void {
  refreshListener = fn;
}

let refreshInFlight: Promise<boolean> | null = null;

/** Performs one refresh; concurrent callers share the same promise. */
export function refreshSession(): Promise<boolean> {
  if (refreshInFlight) return refreshInFlight;
  const rt = tokenStore.getRefresh();
  if (!rt) return Promise.resolve(false);
  refreshInFlight = (async () => {
    try {
      const res = await fetch(`${API_BASE}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ refresh_token: rt }),
      });
      if (!res.ok) return false;
      const data = (await res.json()) as TokenPair & Record<string, unknown>;
      tokenStore.set(data.access_token, data.refresh_token);
      refreshListener?.(data);
      return true;
    } catch {
      return false;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

// ---------------------------------------------------------------- requests
export type QueryValue = string | number | boolean | null | undefined;
export type Query = Record<string, QueryValue>;

export interface RequestOptions {
  query?: Query;
  body?: unknown;
  /** Response handling: json (default), blob, or none (204). */
  responseType?: 'json' | 'blob' | 'none';
  /** Skip auth header + refresh logic (login / refresh endpoints). */
  anonymous?: boolean;
  signal?: AbortSignal;
}

export function buildUrl(path: string, query?: Query): string {
  const url = `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;
  if (!query) return url;
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === '') continue;
    params.append(k, String(v));
  }
  const qs = params.toString();
  return qs ? `${url}?${qs}` : url;
}

async function toApiError(res: Response): Promise<ApiError> {
  let code = `HTTP_${res.status}`;
  let message = res.statusText || 'Request failed';
  let details: ErrorDetails = {};
  try {
    const text = await res.text();
    if (text) {
      const parsed = JSON.parse(text) as unknown;
      if (parsed && typeof parsed === 'object' && 'error' in parsed) {
        const err = (parsed as { error: unknown }).error;
        if (err && typeof err === 'object') {
          const e = err as { code?: unknown; message?: unknown; details?: unknown };
          if (typeof e.code === 'string') code = e.code;
          if (typeof e.message === 'string') message = e.message;
          if (e.details && typeof e.details === 'object') details = e.details as ErrorDetails;
        }
      }
    }
  } catch {
    /* non-JSON error body */
  }
  return new ApiError(res.status, code, message, details);
}

async function doFetch(method: string, path: string, opts: RequestOptions): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  let body: BodyInit | undefined;
  if (opts.body instanceof FormData) {
    body = opts.body;
  } else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(opts.body);
  }
  const token = tokenStore.getAccess();
  if (!opts.anonymous && token) headers.Authorization = `Bearer ${token}`;
  return fetch(buildUrl(path, opts.query), { method, headers, body, signal: opts.signal });
}

export async function request<T>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
  let res: Response;
  try {
    res = await doFetch(method, path, opts);
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e;
    throw new ApiError(0, 'NETWORK_ERROR', 'Cannot reach the server');
  }

  if (res.status === 401 && !opts.anonymous) {
    const ok = await refreshSession();
    if (ok) {
      res = await doFetch(method, path, opts);
    }
    if (!ok || res.status === 401) {
      tokenStore.clear();
      onSessionExpired?.();
      throw await toApiError(res);
    }
  }

  if (!res.ok) throw await toApiError(res);

  const type = opts.responseType ?? 'json';
  if (type === 'none' || res.status === 204) return undefined as T;
  if (type === 'blob') return (await res.blob()) as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export const http = {
  get: <T>(path: string, query?: Query, opts?: Omit<RequestOptions, 'query'>) =>
    request<T>('GET', path, { ...opts, query }),
  post: <T>(path: string, body?: unknown, opts?: RequestOptions) => request<T>('POST', path, { ...opts, body }),
  put: <T>(path: string, body?: unknown, opts?: RequestOptions) => request<T>('PUT', path, { ...opts, body }),
  patch: <T>(path: string, body?: unknown, opts?: RequestOptions) => request<T>('PATCH', path, { ...opts, body }),
  del: <T>(path: string, opts?: RequestOptions) => request<T>('DELETE', path, { ...opts, responseType: 'none' }),
  blob: (path: string, query?: Query) => request<Blob>('GET', path, { query, responseType: 'blob' }),
};

/** Triggers a browser download of a Blob. */
export function saveBlob(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Copies only the listed keys that are present (undefined values are dropped by JSON.stringify anyway). */
export function pick<T extends object, K extends keyof T>(obj: T, keys: readonly K[]): Pick<T, K> {
  const out = {} as Pick<T, K>;
  for (const k of keys) if (k in obj) out[k] = obj[k];
  return out;
}
