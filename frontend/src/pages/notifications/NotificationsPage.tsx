import { App, Badge, Button, List, Segmented, Typography } from 'antd';
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage } from '../../api/client';
import { ntfApi } from '../../api/notifications';
import type { InboxMessage } from '../../api/notifications';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { formatDateTime } from '../../utils/format';
import { usePaging } from '../../utils/pagination';

const isUnread = (m: InboxMessage) => !m.read_at && m.status !== 'READ';

export default function NotificationsPage() {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const [filter, setFilter] = useState<'all' | 'unread'>('all');
  const paging = usePaging(20);
  const q = useQuery({
    queryKey: ['notifications', 'inbox', filter, paging.params],
    queryFn: () => ntfApi.inbox({ unread: filter === 'unread' || undefined, ...paging.params }),
  });
  const read = useMutation({
    mutationFn: (id: string) => ntfApi.markRead(id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['notifications'] }),
    onError: (e) => message.error(errorMessage(e)),
  });
  const pg = paging.table(q.data?.total);
  return (
    <>
      <PageHeader title="Notifications" extra={<Segmented value={filter} onChange={(v) => { setFilter(v as 'all' | 'unread'); paging.reset(); }} options={[{ value: 'all', label: 'All' }, { value: 'unread', label: 'Unread' }]} />} />
      <QueryState isLoading={q.isLoading} error={q.error} onRetry={() => void q.refetch()}>
        <List<InboxMessage>
          bordered
          dataSource={q.data?.items}
          pagination={{ current: pg.current, pageSize: pg.pageSize, total: pg.total, onChange: pg.onChange }}
          renderItem={(m) => (
            <List.Item
              actions={isUnread(m) ? [<Button key="r" type="link" size="small" disabled={read.isPending} onClick={() => read.mutate(m.id)}>Mark read</Button>] : []}
            >
              <List.Item.Meta
                title={<>{isUnread(m) && <Badge status="processing" />} {m.subject ?? '(no subject)'}</>}
                description={
                  <>
                    <Typography.Paragraph style={{ marginBottom: 4, whiteSpace: 'pre-wrap' }}>{m.body}</Typography.Paragraph>
                    <Typography.Text type="secondary">{formatDateTime(m.created_at)}</Typography.Text>
                  </>
                }
              />
            </List.Item>
          )}
        />
      </QueryState>
    </>
  );
}
