import { useState } from 'react';
import { Alert, App, Button, Drawer, Form, Input, Modal, Select, Space, Table, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { adminApi } from '../../api/admin';
import type { AppUser, UserCreate, UserStatus } from '../../api/admin';
import { errorMessage } from '../../api/client';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { StatusTag } from '../../components/StatusTag';
import { formatDateTime } from '../../utils/format';
import { usePaging } from '../../utils/pagination';

interface UserForm {
  username: string;
  email: string;
  display_name: string;
  phone?: string;
  locale?: string;
  status?: UserStatus;
}

function UserDrawer({ user, open, onClose }: { user: AppUser | null; open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const [form] = Form.useForm<UserForm>();
  const save = useMutation({
    mutationFn: (v: UserForm) =>
      user
        ? adminApi.updateUser(user.id, {
            email: v.email,
            display_name: v.display_name,
            phone: v.phone,
            locale: v.locale,
            // PATCH only switches ACTIVE <-> DISABLED; LOCKED is changed through /lock and /unlock
            status: v.status === 'ACTIVE' || v.status === 'DISABLED' ? v.status : undefined,
            row_version: user.row_version,
          })
        : adminApi.createUser(v as UserCreate),
    onSuccess: () => {
      message.success('User saved');
      void qc.invalidateQueries({ queryKey: ['admin', 'users'] });
      onClose();
    },
  });
  return (
    <Drawer
      title={user ? `Edit ${user.username}` : 'New user'}
      open={open}
      onClose={onClose}
      width={420}
      destroyOnHidden
      afterOpenChange={(o) => {
        if (o) {
          form.resetFields();
          save.reset();
          if (user) form.setFieldsValue({ ...user, phone: user.phone ?? undefined });
        }
      }}
      extra={
        <Button type="primary" loading={save.isPending} onClick={() => form.submit()}>
          Save
        </Button>
      }
    >
      {save.error && <Alert type="error" showIcon message={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
      <Form form={form} layout="vertical" onFinish={(v) => save.mutate(v)} disabled={save.isPending} initialValues={{ locale: 'en' }}>
        <Form.Item name="username" label="Username" rules={[{ required: true }]}>
          <Input disabled={!!user} />
        </Form.Item>
        <Form.Item name="display_name" label="Display name" rules={[{ required: true }]}>
          <Input />
        </Form.Item>
        <Form.Item name="email" label="Email" rules={[{ required: true, type: 'email' }]}>
          <Input />
        </Form.Item>
        <Form.Item name="phone" label="Phone">
          <Input />
        </Form.Item>
        <Form.Item name="locale" label="Locale">
          <Select options={[{ value: 'en', label: 'English' }, { value: 'ar', label: 'العربية' }]} />
        </Form.Item>
        {user && (
          <Form.Item name="status" label="Status">
            <Select options={['ACTIVE', 'DISABLED'].map((s) => ({ value: s, label: s }))} />
          </Form.Item>
        )}
        {!user && (
          <Typography.Paragraph type="secondary">
            The user must change the password at first sign-in. Use “Reset password” to issue a temporary password.
          </Typography.Paragraph>
        )}
      </Form>
    </Drawer>
  );
}

function RolesModal({ user, onClose }: { user: AppUser | null; onClose: () => void }) {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const roles = useQuery({ queryKey: ['admin', 'roles', 'all'], queryFn: () => adminApi.listRoles({ limit: 500 }), enabled: !!user });
  const detail = useQuery({ queryKey: ['admin', 'users', user?.id], queryFn: () => adminApi.getUser(user?.id ?? ''), enabled: !!user });
  const [selected, setSelected] = useState<string[] | null>(null);
  const current = selected ?? detail.data?.roles?.map((r) => r.id) ?? [];
  const save = useMutation({
    mutationFn: () => adminApi.setUserRoles(user?.id ?? '', current),
    onSuccess: () => {
      message.success('Roles updated');
      void qc.invalidateQueries({ queryKey: ['admin', 'users'] });
      setSelected(null);
      onClose();
    },
  });
  return (
    <Modal
      title={`Roles for ${user?.username ?? ''}`}
      open={!!user}
      onCancel={() => {
        setSelected(null);
        onClose();
      }}
      onOk={() => save.mutate()}
      okButtonProps={{ loading: save.isPending, disabled: detail.isLoading }}
      destroyOnHidden
    >
      {save.error && <Alert type="error" showIcon message={errorMessage(save.error)} style={{ marginBottom: 12 }} />}
      <QueryState isLoading={roles.isLoading || detail.isLoading} error={roles.error ?? detail.error}>
        <Select
          mode="multiple"
          style={{ width: '100%' }}
          value={current}
          onChange={setSelected}
          optionFilterProp="label"
          options={roles.data?.items.map((r) => ({ value: r.id, label: `${r.name} (${r.code})` }))}
        />
      </QueryState>
    </Modal>
  );
}

export default function UsersPage() {
  const qc = useQueryClient();
  const { message, modal } = App.useApp();
  const paging = usePaging();
  const [search, setSearch] = useState('');
  const [editing, setEditing] = useState<AppUser | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [rolesFor, setRolesFor] = useState<AppUser | null>(null);
  const q = useQuery({
    queryKey: ['admin', 'users', paging.params, search],
    queryFn: () => adminApi.listUsers({ ...paging.params, q: search || undefined }),
  });

  const action = useMutation({
    mutationFn: async ({ kind, u }: { kind: 'lock' | 'unlock' | 'reset'; u: AppUser }) => {
      if (kind === 'lock') await adminApi.lockUser(u.id);
      else if (kind === 'unlock') await adminApi.unlockUser(u.id);
      else return adminApi.resetPassword(u.id);
      return null;
    },
    onSuccess: (res, { kind, u }) => {
      void qc.invalidateQueries({ queryKey: ['admin', 'users'] });
      if (kind === 'reset' && res) {
        modal.info({
          title: `Temporary password for ${u.username}`,
          content: (
            <>
              <Typography.Paragraph>This password is shown only once. The user must change it at next sign-in.</Typography.Paragraph>
              <Typography.Text code copyable strong>
                {res.temporary_password}
              </Typography.Text>
            </>
          ),
        });
      } else message.success(kind === 'lock' ? 'User locked' : 'User unlocked');
    },
    onError: (e) => message.error(errorMessage(e)),
  });

  const columns: ColumnsType<AppUser> = [
    { title: 'Username', dataIndex: 'username' },
    { title: 'Name', dataIndex: 'display_name' },
    { title: 'Email', dataIndex: 'email' },
    { title: 'Status', dataIndex: 'status', render: (s: string) => <StatusTag status={s} /> },
    { title: 'Last login', dataIndex: 'last_login_at', render: (v: string | null) => formatDateTime(v) },
    {
      title: 'Actions',
      key: 'a',
      render: (_, u) => (
        <Space size={0} wrap>
          <Button type="link" onClick={() => { setEditing(u); setDrawerOpen(true); }}>Edit</Button>
          <Button type="link" onClick={() => setRolesFor(u)}>Roles</Button>
          {u.status === 'LOCKED' ? (
            <Button type="link" disabled={action.isPending} onClick={() => action.mutate({ kind: 'unlock', u })}>Unlock</Button>
          ) : (
            <Button type="link" danger disabled={action.isPending} onClick={() => action.mutate({ kind: 'lock', u })}>Lock</Button>
          )}
          <Button
            type="link"
            disabled={action.isPending}
            onClick={() =>
              modal.confirm({
                title: `Reset password for ${u.username}?`,
                content: 'A temporary password will be generated and shown once.',
                onOk: () => action.mutateAsync({ kind: 'reset', u }),
              })
            }
          >
            Reset password
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        title="Users"
        extra={
          <>
            <Input.Search placeholder="Search" allowClear onSearch={(v) => { setSearch(v); paging.reset(); }} style={{ width: 220 }} />
            <Button type="primary" icon={<PlusOutlined />} onClick={() => { setEditing(null); setDrawerOpen(true); }}>
              New user
            </Button>
          </>
        }
      />
      <QueryState isLoading={false} error={q.error} onRetry={() => void q.refetch()}>
        <Table rowKey="id" loading={q.isLoading} columns={columns} dataSource={q.data?.items} pagination={paging.table(q.data?.total)} scroll={{ x: true }} />
      </QueryState>
      <UserDrawer user={editing} open={drawerOpen} onClose={() => setDrawerOpen(false)} />
      <RolesModal user={rolesFor} onClose={() => setRolesFor(null)} />
    </>
  );
}
