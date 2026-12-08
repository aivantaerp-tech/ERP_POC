import type { ReactNode } from 'react';
import { Result } from 'antd';
import { useAuth } from './useAuth';

export interface RequirePrivilegeProps {
  /** One code, or a list where holding any one is enough. */
  code: string | string[];
  children: ReactNode;
  /** What to render when the user lacks the privilege. Defaults to nothing. */
  fallback?: ReactNode;
  /** Render a 403 page instead of nothing (use for route guards). */
  page?: boolean;
}

export function RequirePrivilege({ code, children, fallback = null, page = false }: RequirePrivilegeProps) {
  const { can } = useAuth();
  if (can(code)) return <>{children}</>;
  if (page) return <Result status="403" title="Not authorized" subTitle="You do not have access to this page." />;
  return <>{fallback}</>;
}
