import { Badge, Button, Tooltip } from 'antd';
import { BellOutlined } from '@ant-design/icons';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { ntfApi } from '../api/notifications';

export const inboxUnreadKey = ['notifications', 'unread-count'] as const;

export function NotificationBell() {
  const nav = useNavigate();
  const q = useQuery({
    queryKey: inboxUnreadKey,
    queryFn: () => ntfApi.inbox({ unread: true, limit: 50 }),
    // Prefer server total when it filtered by unread; otherwise count client-side.
    select: (d) => {
      const unread = d.items.filter((m) => !m.read_at && m.status !== 'READ').length;
      return unread === d.items.length ? Math.max(d.total, unread) : unread;
    },
    refetchInterval: 60_000,
  });
  return (
    <Tooltip title={q.isError ? 'Notifications unavailable' : 'Notifications'}>
      <Badge count={q.data ?? 0} size="small" overflowCount={99}>
        <Button type="text" aria-label="Notifications" icon={<BellOutlined style={{ fontSize: 18 }} />} onClick={() => nav('/notifications')} />
      </Badge>
    </Tooltip>
  );
}
