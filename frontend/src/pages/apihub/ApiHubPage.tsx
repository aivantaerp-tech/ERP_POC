import { useState } from 'react';
import { Alert, App, Button, Form, Input, InputNumber, Modal, Select, Space, Table, Tabs, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { adminApi } from '../../api/admin';
import { apiHubApi } from '../../api/apihub';
import type { ApiClient, ApiKey, Webhook } from '../../api/apihub';
import { errorMessage } from '../../api/client';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { formatDateTime } from '../../utils/format';

interface ClientForm { name: string; run_as_user_id: string; rate_limit_per_min: number; allowed_ips?: string }
interface WebhookForm { client_id?: string; event_code: string; target_url: string }

function ClientsTab() {
  const qc = useQueryClient();
  const { message, modal } = App.useApp();
  const q = useQuery({ queryKey: ['apihub', 'clients'], queryFn: apiHubApi.clients });
  const users = useQuery({ queryKey: ['admin', 'users', 'picker'], queryFn: () => adminApi.listUsers({ limit: 200 }) });
  const [open, setOpen] = useState(false);
  const [form] = Form.useForm<ClientForm>();
  const [newKey, setNewKey] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: (v: ClientForm) =>
      apiHubApi.createClient({ ...v, allowed_ips: v.allowed_ips ? v.allowed_ips.split(/[\s,]+/).filter(Boolean) : undefined }),
    onSuccess: () => { message.success('Client created'); setOpen(false); void qc.invalidateQueries({ queryKey: ['apihub', 'clients'] }); },
  });
  const key = useMutation({
    mutationFn: (c: ApiClient) => apiHubApi.createKey(c.id, {}),
    onSuccess: (r) => { setNewKey(r.key); void qc.invalidateQueries({ queryKey: ['apihub', 'clients'] }); },
    onError: (e) => message.error(errorMessage(e)),
  });
  const revoke = useMutation({
    mutationFn: (k: ApiKey) => apiHubApi.revokeKey(k.id),
    onSuccess: () => { message.success('Key revoked'); void qc.invalidateQueries({ queryKey: ['apihub', 'clients'] }); },
    onError: (e) => message.error(errorMessage(e)),
  });

  const columns: ColumnsType<ApiClient> = [
    { title: 'Name', dataIndex: 'name' },
    { title: 'Runs as', dataIndex: 'run_as_user_id', render: (id: string) => users.data?.items.find((u) => u.id === id)?.username ?? id },
    { title: 'Rate / min', dataIndex: 'rate_limit_per_min' },
    { title: 'Enabled', dataIndex: 'is_enabled', render: (v: boolean) => (v ? <Tag color="green">Yes</Tag> : <Tag>No</Tag>) },
    { title: 'Created', dataIndex: 'created_at', render: formatDateTime },
    { title: '', key: 'a', render: (_, c) => <Button type="link" loading={key.isPending && key.variables?.id === c.id} disabled={key.isPending} onClick={() => key.mutate(c)}>Create key</Button> },
  ];
  const keyCols: ColumnsType<ApiKey> = [
    { title: 'Prefix', dataIndex: 'key_prefix', render: (p: string) => <Typography.Text code>{p}…</Typography.Text> },
    { title: 'Scopes', dataIndex: 'scopes', render: (s: string[]) => s.map((x) => <Tag key={x}>{x}</Tag>) },
    { title: 'Last used', dataIndex: 'last_used_at', render: formatDateTime },
    { title: 'Expires', dataIndex: 'expires_at', render: formatDateTime },
    { title: 'Status', key: 's', render: (_, k) => (k.revoked_at ? <Tag>Revoked</Tag> : <Tag color="green">Active</Tag>) },
    { title: '', key: 'a', render: (_, k) => !k.revoked_at && <Button type="link" danger disabled={revoke.isPending} onClick={() => modal.confirm({ title: 'Revoke this key?', onOk: () => revoke.mutateAsync(k) })}>Revoke</Button> },
  ];

  return (
    <>
      <Button type="primary" icon={<PlusOutlined />} style={{ marginBottom: 12 }} onClick={() => { create.reset(); form.resetFields(); setOpen(true); }}>New client</Button>
      <QueryState isLoading={false} error={q.error} onRetry={() => void q.refetch()}>
        <Table
          rowKey="id"
          size="small"
          loading={q.isLoading}
          columns={columns}
          dataSource={q.data?.items}
          pagination={false}
          expandable={{ rowExpandable: (c) => (c.keys?.length ?? 0) > 0, expandedRowRender: (c) => <Table rowKey="id" size="small" columns={keyCols} dataSource={c.keys} pagination={false} /> }}
        />
      </QueryState>
      <Modal title="New API client" open={open} onCancel={() => setOpen(false)} onOk={() => form.submit()} okButtonProps={{ loading: create.isPending }} destroyOnHidden>
        {create.error && <Alert type="error" showIcon message={errorMessage(create.error)} style={{ marginBottom: 12 }} />}
        <Form form={form} layout="vertical" onFinish={(v) => create.mutate(v)} disabled={create.isPending} initialValues={{ rate_limit_per_min: 600 }}>
          <Form.Item name="name" label="Name" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="run_as_user_id" label="Run as user" rules={[{ required: true }]} extra="The integration acts with this user's roles.">
            <Select showSearch optionFilterProp="label" loading={users.isLoading} options={users.data?.items.map((u) => ({ value: u.id, label: `${u.display_name} (${u.username})` }))} />
          </Form.Item>
          <Form.Item name="rate_limit_per_min" label="Rate limit per minute"><InputNumber min={1} /></Form.Item>
          <Form.Item name="allowed_ips" label="Allowed IPs / CIDRs" extra="Comma or space separated; empty = any"><Input /></Form.Item>
        </Form>
      </Modal>
      <Modal title="New API key" open={!!newKey} onCancel={() => setNewKey(null)} footer={<Button type="primary" onClick={() => setNewKey(null)}>I have stored the key</Button>} closable={false} maskClosable={false}>
        <Alert type="warning" showIcon message="Copy this key now. It will not be shown again." style={{ marginBottom: 12 }} />
        <Typography.Paragraph copyable={{ text: newKey ?? '' }} code style={{ wordBreak: 'break-all' }}>{newKey}</Typography.Paragraph>
      </Modal>
    </>
  );
}

function WebhooksTab() {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const q = useQuery({ queryKey: ['apihub', 'webhooks'], queryFn: apiHubApi.webhooks });
  const clients = useQuery({ queryKey: ['apihub', 'clients'], queryFn: apiHubApi.clients });
  const [open, setOpen] = useState(false);
  const [form] = Form.useForm<WebhookForm>();
  const [newSecret, setNewSecret] = useState<string | null>(null);
  const create = useMutation({
    mutationFn: (v: WebhookForm) => apiHubApi.createWebhook(v),
    onSuccess: (res) => {
      message.success('Webhook created');
      setOpen(false);
      setNewSecret(res.secret);
      void qc.invalidateQueries({ queryKey: ['apihub', 'webhooks'] });
    },
  });
  const columns: ColumnsType<Webhook> = [
    { title: 'Event', dataIndex: 'event_code' },
    { title: 'Target URL', dataIndex: 'target_url' },
    { title: 'Client', dataIndex: 'client_id', render: (id: string | null) => clients.data?.items.find((c) => c.id === id)?.name ?? '' },
    { title: 'Enabled', dataIndex: 'is_enabled', render: (v: boolean) => (v ? <Tag color="green">Yes</Tag> : <Tag>No</Tag>) },
  ];
  return (
    <>
      <Button type="primary" icon={<PlusOutlined />} style={{ marginBottom: 12 }} onClick={() => { create.reset(); form.resetFields(); setOpen(true); }}>New webhook</Button>
      <QueryState isLoading={false} error={q.error} onRetry={() => void q.refetch()}>
        <Table rowKey="id" size="small" loading={q.isLoading} columns={columns} dataSource={q.data?.items} pagination={false} />
      </QueryState>
      <Modal title="New webhook" open={open} onCancel={() => setOpen(false)} onOk={() => form.submit()} okButtonProps={{ loading: create.isPending }} destroyOnHidden>
        {create.error && <Alert type="error" showIcon message={errorMessage(create.error)} style={{ marginBottom: 12 }} />}
        <Form form={form} layout="vertical" onFinish={(v) => create.mutate(v)} disabled={create.isPending}>
          <Form.Item name="event_code" label="Event" rules={[{ required: true }]}><Input placeholder="gl.journal.posted" /></Form.Item>
          <Form.Item name="target_url" label="Target URL" rules={[{ required: true, pattern: /^https:\/\//, message: 'Must be an https:// URL' }]}><Input /></Form.Item>
          <Form.Item name="client_id" label="Client"><Select allowClear options={clients.data?.items.map((c) => ({ value: c.id, label: c.name }))} /></Form.Item>
        </Form>
      </Modal>
      <Modal title="Webhook signing secret" open={!!newSecret} onCancel={() => setNewSecret(null)} footer={<Button type="primary" onClick={() => setNewSecret(null)}>I have stored the secret</Button>} closable={false} maskClosable={false}>
        <Alert type="warning" showIcon message="Copy this secret now. It will not be shown again. Deliveries carry X-ERP-Signature: sha256=HMAC(secret, timestamp + '.' + body)." style={{ marginBottom: 12 }} />
        <Typography.Paragraph copyable={{ text: newSecret ?? '' }} code style={{ wordBreak: 'break-all' }}>{newSecret}</Typography.Paragraph>
      </Modal>
    </>
  );
}

export default function ApiHubPage() {
  return (
    <>
      <PageHeader title="API hub" extra={<Space><Typography.Link href="/api/docs" target="_blank" rel="noreferrer">API docs</Typography.Link></Space>} />
      <Tabs items={[{ key: 'c', label: 'Clients & keys', children: <ClientsTab /> }, { key: 'w', label: 'Webhooks', children: <WebhooksTab /> }]} />
    </>
  );
}
