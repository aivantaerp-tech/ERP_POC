import { Descriptions, Empty, Timeline, Typography } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { wfApi } from '../../api/workflow';
import { QueryState } from '../../components/QueryState';
import { StatusTag } from '../../components/StatusTag';
import { formatDateTime } from '../../utils/format';

const COLOR: Record<string, string> = { APPROVE: 'green', APPROVED: 'green', REJECT: 'red', REJECTED: 'red', DELEGATE: 'blue', DELEGATED: 'blue' };

export function InstanceHistory({ instanceId }: { instanceId: string }) {
  const q = useQuery({ queryKey: ['wf', 'instance', instanceId], queryFn: () => wfApi.instance(instanceId) });
  const inst = q.data;
  return (
    <QueryState isLoading={q.isLoading} error={q.error} onRetry={() => void q.refetch()}>
      {inst && (
        <>
          <Descriptions size="small" column={2} style={{ marginBottom: 16 }}>
            <Descriptions.Item label="Status"><StatusTag status={inst.status} /></Descriptions.Item>
            <Descriptions.Item label="Current step">{inst.current_step ?? '—'}</Descriptions.Item>
            <Descriptions.Item label="Started">{formatDateTime(inst.started_at)}</Descriptions.Item>
            <Descriptions.Item label="Completed">{formatDateTime(inst.completed_at) || '—'}</Descriptions.Item>
          </Descriptions>
          {inst.history.length === 0 ? (
            <Empty description="No history yet" />
          ) : (
            <Timeline
              items={inst.history.map((h) => ({
                key: h.id,
                color: COLOR[h.action] ?? 'gray',
                children: (
                  <>
                    <Typography.Text strong>{h.action}</Typography.Text> · {h.actor_name ?? h.actor_id ?? 'system'} · {formatDateTime(h.occurred_at)}
                    {h.comments && <div><Typography.Text type="secondary">“{h.comments}”</Typography.Text></div>}
                  </>
                ),
              }))}
            />
          )}
        </>
      )}
    </QueryState>
  );
}
