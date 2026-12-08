import { useState } from 'react';
import { Alert, App, Button, Descriptions, Divider, Drawer, Input, Select, Space, Table, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { adminApi } from '../../api/admin';
import { errorMessage } from '../../api/client';
import { wfApi } from '../../api/workflow';
import type { WfTask } from '../../api/workflow';
import { useAuth } from '../../auth/useAuth';
import { P } from '../../auth/privileges';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { formatDateTime, formatMoney } from '../../utils/format';
import { InstanceHistory } from './HistoryTimeline';

const DOC_LINKS: Record<string, (id: string) => string> = {
  'gl.journal_header': (id) => `/gl/journals/${id}`,
};

function renderSummaryValue(k: string, v: unknown): string {
  if (typeof v === 'number' && /total|amount|_dr|_cr/.test(k)) return formatMoney(v);
  if (v === null || v === undefined) return '';
  return typeof v === 'object' ? JSON.stringify(v) : String(v);
}

function TaskDrawer({ task, onClose }: { task: WfTask | null; onClose: () => void }) {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const { can } = useAuth();
  const [comments, setComments] = useState('');
  const [delegateTo, setDelegateTo] = useState('');
  const users = useQuery({ queryKey: ['admin', 'users', 'picker'], queryFn: () => adminApi.listUsers({ limit: 200 }), enabled: !!task && can(P.USER_MANAGE) });
  const act = useMutation({
    mutationFn: (kind: 'approve' | 'reject' | 'delegate') => {
      const id = task?.id ?? '';
      if (kind === 'approve') return wfApi.approve(id, comments);
      if (kind === 'reject') return wfApi.reject(id, comments);
      return wfApi.delegate(id, delegateTo, comments || undefined);
    },
    onSuccess: (_, kind) => {
      message.success(kind === 'approve' ? 'Approved' : kind === 'reject' ? 'Rejected' : 'Delegated');
      void qc.invalidateQueries({ queryKey: ['wf'] });
      void qc.invalidateQueries({ queryKey: ['gl', 'journals'] });
      setComments('');
      setDelegateTo('');
      onClose();
    },
  });
  const docLink = task?.entity_code && task.entity_id ? DOC_LINKS[task.entity_code]?.(task.entity_id) : undefined;
  const summary = task?.document ?? task?.summary ?? null;

  return (
    <Drawer title={task ? `Task: ${task.step_code}` : ''} open={!!task} onClose={onClose} width={560} destroyOnHidden afterOpenChange={(o) => o && act.reset()}>
      {task && (
        <>
          {act.error && <Alert type="error" showIcon message={errorMessage(act.error)} style={{ marginBottom: 12 }} />}
          <Descriptions size="small" column={1} bordered>
            <Descriptions.Item label="Document">{task.entity_code ?? '—'} {docLink && <Link to={docLink}>Open</Link>}</Descriptions.Item>
            <Descriptions.Item label="Received">{formatDateTime(task.created_at)}</Descriptions.Item>
            <Descriptions.Item label="Due">{formatDateTime(task.due_at) || '—'}</Descriptions.Item>
            {summary &&
              Object.entries(summary).map(([k, v]) => (
                <Descriptions.Item key={k} label={k.replace(/_/g, ' ')}>{renderSummaryValue(k, v)}</Descriptions.Item>
              ))}
          </Descriptions>
          <Divider orientation="left">Decision</Divider>
          <Input.TextArea rows={3} placeholder="Comments" value={comments} onChange={(e) => setComments(e.target.value)} disabled={act.isPending} />
          <Space style={{ marginTop: 12 }} wrap>
            <Button type="primary" loading={act.isPending && act.variables === 'approve'} disabled={act.isPending} onClick={() => act.mutate('approve')}>Approve</Button>
            <Button danger loading={act.isPending && act.variables === 'reject'} disabled={act.isPending || !comments.trim()} title={!comments.trim() ? 'A comment is required to reject' : undefined} onClick={() => act.mutate('reject')}>
              Reject
            </Button>
          </Space>
          <Divider orientation="left">Delegate</Divider>
          <Space.Compact style={{ width: '100%' }}>
            {users.data ? (
              <Select style={{ width: '100%' }} showSearch optionFilterProp="label" placeholder="Choose user" value={delegateTo || undefined} onChange={setDelegateTo}
                options={users.data.items.map((u) => ({ value: u.id, label: `${u.display_name} (${u.username})` }))} />
            ) : (
              <Input placeholder="User id" value={delegateTo} onChange={(e) => setDelegateTo(e.target.value.trim())} />
            )}
            <Button loading={act.isPending && act.variables === 'delegate'} disabled={act.isPending || !delegateTo} onClick={() => act.mutate('delegate')}>Delegate</Button>
          </Space.Compact>
          <Divider orientation="left">History</Divider>
          <InstanceHistory instanceId={task.instance_id} />
        </>
      )}
    </Drawer>
  );
}

export default function InboxPage() {
  const q = useQuery({ queryKey: ['wf', 'tasks', 'OPEN'], queryFn: () => wfApi.myTasks('OPEN') });
  const [task, setTask] = useState<WfTask | null>(null);
  const columns: ColumnsType<WfTask> = [
    { title: 'Step', dataIndex: 'step_code' },
    { title: 'Document', key: 'doc', render: (_, t) => { const d = t.document ?? t.summary; return (d?.title as string | undefined) ?? (d?.journal_no as string | undefined) ?? t.entity_code ?? ''; } },
    { title: 'Received', dataIndex: 'created_at', render: formatDateTime },
    { title: 'Due', dataIndex: 'due_at', render: (v: string | null) => (v ? <Typography.Text type={new Date(v) < new Date() ? 'danger' : undefined}>{formatDateTime(v)}</Typography.Text> : '') },
    { title: '', key: 'a', render: (_, t) => <Button type="link" onClick={() => setTask(t)}>Open</Button> },
  ];
  return (
    <>
      <PageHeader title="My approvals" extra={<Button onClick={() => void q.refetch()} loading={q.isFetching}>Refresh</Button>} />
      <QueryState isLoading={false} error={q.error} onRetry={() => void q.refetch()}>
        <Table rowKey="id" loading={q.isLoading} columns={columns} dataSource={q.data?.items} pagination={{ pageSize: 50 }} locale={{ emptyText: 'No open tasks' }} />
      </QueryState>
      <TaskDrawer task={task} onClose={() => setTask(null)} />
    </>
  );
}
