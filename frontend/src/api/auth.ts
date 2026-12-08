import { http } from './client';
import type { TokenPair } from './client';
import type { UUID } from './types';

export interface CurrentUser {
  id: UUID;
  username: string;
  display_name: string;
  must_change_password: boolean;
  privileges: string[];
  locale?: string;
}

export interface LoginRequest {
  tenant_code: string;
  username: string;
  password: string;
}

export interface LoginResponse extends TokenPair {
  user: CurrentUser;
}

export const authApi = {
  login: (body: LoginRequest) => http.post<LoginResponse>('/auth/login', body, { anonymous: true }),
  logout: (refresh_token: string) =>
    http.post<void>('/auth/logout', { refresh_token }, { responseType: 'none' }),
  changePassword: (current_password: string, new_password: string) =>
    http.post<void>('/auth/change-password', { current_password, new_password }, { responseType: 'none' }),
  me: () => http.get<CurrentUser>('/auth/me'),
};
