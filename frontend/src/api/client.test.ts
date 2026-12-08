import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, http, setSessionExpiredHandler, tokenStore } from './client';
import { jsonResponse } from '../test/utils';

afterEach(() => {
  vi.restoreAllMocks();
  tokenStore.clear();
  setSessionExpiredHandler(null);
});

describe('api client', () => {
  it('maps the error envelope to ApiError', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({ error: { code: 'STALE_ROW', message: 'Changed', details: { row_version: 3 } } }, 409));
    const err = await http.get('/x').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: 'STALE_ROW', message: 'Changed', details: { row_version: 3 } });
  });

  it('attaches the token, refreshes once on 401 and retries', async () => {
    tokenStore.set('old', 'r1');
    const fetchMock = vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'TOKEN_EXPIRED', message: 'expired' } }, 401))
      .mockResolvedValueOnce(jsonResponse({ access_token: 'new', refresh_token: 'r2', expires_in: 900 }))
      .mockResolvedValueOnce(jsonResponse({ ok: true }));
    await expect(http.get<{ ok: boolean }>('/me')).resolves.toEqual({ ok: true });
    const headers = (i: number) => (fetchMock.mock.calls[i][1]?.headers ?? {}) as Record<string, string>;
    expect(headers(0).Authorization).toBe('Bearer old');
    expect(String(fetchMock.mock.calls[1][0])).toContain('/auth/refresh');
    expect(headers(2).Authorization).toBe('Bearer new');
    expect(tokenStore.getRefresh()).toBe('r2');
  });

  it('logs out when refresh fails', async () => {
    tokenStore.set('old', 'r1');
    const expired = vi.fn();
    setSessionExpiredHandler(expired);
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'UNAUTHORIZED', message: 'no' } }, 401))
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'REFRESH_REUSED', message: 'no' } }, 401));
    await expect(http.get('/me')).rejects.toMatchObject({ status: 401 });
    expect(expired).toHaveBeenCalledOnce();
    expect(tokenStore.getAccess()).toBeNull();
    expect(tokenStore.getRefresh()).toBeNull();
  });
});
