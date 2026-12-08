import { useState } from 'react';
import { Button, Card, DatePicker, Form, Input, Table, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import type { Dayjs } from 'dayjs';
import { useQuery } from '@tanstack/react-query';
import { adminApi } from '../../api/admin';
import type { AuditEntry, AuditFilter } from '../../api/admin';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { formatDateTime } from '../../utils/format';
import { usePaging } from '../../utils/pagination';

interface FilterForm {
  entity_code?: string;
  entity_id?: string;
  user_id?: string;
  range?: [Dayjs | null, Dayjs | null] | null;
}

export default function AuditPage() {
  const paging = usePaging();
  const [filter, setFilter] = useState<AuditFilter>({});
  const q = useQuery({ queryKey: ['admin', 'audit', filter, paging.params], queryFn: () => adminApi.audit({ ...filter, ...paging.params }) });

  const onFinish = (v: FilterForm) => {
    setFilter({
      entity_code: v.entity_code || undefined,
      entity_id: v.entity_id || undefined,
      user_id: v.user_id || undefined,
      from: v.range?.[0]?.startOf('day').toISOString(),
      to: v.range?.[1]?.endOf('day').toISOString(),
    });
    paging.reset();
  };

  const columns: ColumnsType<AuditEntry> = [
    { title: 'When', dataIndex: 'occurred_at', render: (v: string) => formatDateTime(v), width: 160 },
    { title: 'User', key: 'u', render: (_, r) => r.username ?? r.user_id ?? '—' },
    { title: 'Action', dataIndex: 'action' },
    { title: 'Entity', dataIndex: 'entity_code' },
    { title: 'Entity id', dataIndex: 'entity_id', ellipsis: true },
    { title: 'IP', dataIndex: 'ip_address' },
  ];

  return (
    <>
      <PageHeader title="Audit log" />
      <Card size="small" style={{ marginBottom: 16 }}>
        <Form layout="inline" onFinish={onFinish}>
          <Form.Item name="entity_code" label="Entity"><Input placeholder="gl.journal_header" allowClear /></Form.Item>
          <Form.Item name="entity_id" label="Entity id"><Input allowClear /></Form.Item>
          <Form.Item name="user_id" label="User id"><Input allowClear /></Form.Item>
          <Form.Item name="range" label="Date"><DatePicker.RangePicker /></Form.Item>
          <Button type="primary" htmlType="submit">Filter</Button>
        </Form>
      </Card>
      <QueryState isLoading={false} error={q.error} onRetry={() => void q.refetch()}>
        <Table
          rowKey="id"
          size="small"
          loading={q.isLoading}
          columns={columns}
          dataSource={q.data?.items}
          pagination={paging.table(q.data?.total)}
          expandable={{
            rowExpandable: (r) => !!(r.old_values || r.new_values),
            expandedRowRender: (r) => (
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
                <div>
                  <Typography.Text strong>Before</Typography.Text>
                  <pre style={{ fontSize: 12 }}>{JSON.stringify(r.old_values, null, 2)}</pre>
                </div>
                <div>
                  <Typography.Text strong>After</Typography.Text>
                  <pre style={{ fontSize: 12 }}>{JSON.stringify(r.new_values, null, 2)}</pre>
                </div>
              </div>
            ),
          }}
        />
      </QueryState>
    </>
  );
}
