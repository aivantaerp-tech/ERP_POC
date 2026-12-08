import type { ReactNode } from 'react';
import { Alert, Button, Skeleton } from 'antd';
import { errorMessage } from '../api/client';

export interface QueryStateProps {
  isLoading: boolean;
  error: unknown;
  onRetry?: () => void;
  children: ReactNode;
}

/** Standard loading / error wrapper for a page section. */
export function QueryState({ isLoading, error, onRetry, children }: QueryStateProps) {
  if (isLoading) return <Skeleton active paragraph={{ rows: 6 }} />;
  if (error) {
    return (
      <Alert
        type="error"
        showIcon
        message="Could not load data"
        description={errorMessage(error)}
        action={onRetry ? <Button size="small" onClick={onRetry}>Retry</Button> : undefined}
      />
    );
  }
  return <>{children}</>;
}

export function ErrorAlert({ error }: { error: unknown }) {
  if (!error) return null;
  return <Alert type="error" showIcon message={errorMessage(error)} style={{ marginBottom: 16 }} />;
}
