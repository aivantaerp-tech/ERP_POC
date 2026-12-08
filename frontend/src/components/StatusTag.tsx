import { Tag } from 'antd';

const COLORS: Record<string, string> = {
  DRAFT: 'default',
  PENDING_APPROVAL: 'processing',
  IN_PROGRESS: 'processing',
  APPROVED: 'success',
  POSTED: 'green',
  REJECTED: 'error',
  REVERSED: 'purple',
  OPEN: 'success',
  CLOSED: 'default',
  PERMANENTLY_CLOSED: 'error',
  NEVER_OPENED: 'default',
  FUTURE: 'blue',
  ACTIVE: 'success',
  LOCKED: 'warning',
  DISABLED: 'default',
  FAILED: 'error',
  COMPLETED: 'success',
  VALIDATED: 'success',
  ERROR: 'error',
  OK: 'success',
  LOADED: 'green',
};

export function StatusTag({ status }: { status: string }) {
  return <Tag color={COLORS[status] ?? 'default'}>{status.replace(/_/g, ' ')}</Tag>;
}
