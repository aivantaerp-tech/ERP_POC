import { useMemo, useState } from 'react';
import { Alert, App, Button, Card, Checkbox, Col, Drawer, Form, Input, Row, Space, Table, Tag } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { adminApi } from '../../api/admin';
import type { Privilege, Role } from '../../api/admin';
import { errorMessage } from '../../api/client';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { usePaging } from '../../utils/pagination';

interface RoleForm {
  code: string;
  name: string;
  description?: string;
}

function RoleDrawer({ roleId, open, onClose }: { roleId: string | null; open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const [form] = Form.useForm<RoleForm>();
  const privs = useQuery({ queryKey: ['admin', 'privileges'], queryFn: adminApi.listPrivileges, enabled: open });
  const role = useQuery({ queryKey: ['admin', 'roles', roleId], queryFn: () => adminApi.getRole(roleId ?? ''), enabled: open && !!roleId });
  const [checked, setChecked] = useState<string[] | null>(null);
  const selected = checked ?? role.data?.privileges ?? [];

  const grouped = useMemo(() => {
    const m = new Map<string, Privilege[]>();
    for (const p of privs.data?.items ?? []) m.set(p.module, [...(m.get(p.module) ?? []), p]);
    return [...m.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [privs.data]);

  const save = useMutation({
    mutationFn: async (v: RoleForm) => {
      const r = roleId ? await adminApi.updateRole(roleId, { name: v.name, description: v.description }) : await adminApi.createRole(v);
      await adminApi.setRolePrivileges(r.id ?? roleId ?? '', selected);
      return r;
    },
    onSuccess: () => {
      message.success('Role saved');
      void qc.invalidateQueries({ queryKey: ['admin', 'roles'] });
      onClose();
    },
  });

  const toggleModule = (codes: string[], on: boolean) =>
    setChecked(on ? [...new Set([...selected, ...codes])] : selected.filter((c) => !codes.includes(c)));

  return (
    <Drawer
      title={roleId ? 'Edit role' : 'New role'}
      open={open}
      onClose={onClose}
      width={640}
      destroyOnHidden
      afterOpenChange={(o) => {
        if (o) {
          setChecked(null);
          save.reset();
          form.resetFields();
        }
      }}
      extra={
        <Button type="primary" loading={save.isPending} disabled={role.data?.is_system} onClick={() => form.submit()}>
          Save
        </Button>
      }
    >
      {save.error && <Alert type="error" showIcon message={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
      {role.data?.is_system && <Alert type="info" showIcon message="System roles are read-only." style={{ marginBottom: 16 }} />}
      <QueryState isLoading={privs.isLoading || (!!roleId && role.isLoading)} error={privs.error ?? role.error}>
        <Form
          form={form}
          layout="vertical"
          onFinish={(v) => save.mutate(v)}
          disabled={save.isPending || role.data?.is_system}
          initialValues={role.data ?? undefined}
          key={role.data?.id ?? 'new'}
        >
          <Row gutter={16}>
            <Col span={10}>
              <Form.Item name="code" label="Code" rules={[{ required: true, pattern: /^[A-Z][A-Z0-9_]*$/, message: 'Upper-case code, e.g. GL_CLERK' }]}>
                <Input disabled={!!roleId} />
              </Form.Item>
            </Col>
            <Col span={14}>
              <Form.Item name="name" label="Name" rules={[{ required: true }]}>
                <Input />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="description" label="Description">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Space direction="vertical" style={{ width: '100%' }}>
            {grouped.map(([module, list]) => {
              const codes = list.map((p) => p.code);
              const n = codes.filter((c) => selected.includes(c)).length;
              return (
                <Card
                  key={module}
                  size="small"
                  title={
                    <Checkbox
                      checked={n === codes.length}
                      indeterminate={n > 0 && n < codes.length}
                      onChange={(e) => toggleModule(codes, e.target.checked)}
                    >
                      {module}
                    </Checkbox>
                  }
                >
                  <Checkbox.Group
                    style={{ display: 'flex', flexDirection: 'column', gap: 4 }}
                    value={selected.filter((c) => codes.includes(c))}
                    onChange={(vals) => setChecked([...selected.filter((c) => !codes.includes(c)), ...(vals as string[])])}
                    options={list.map((p) => ({ value: p.code, label: `${p.description} (${p.code})` }))}
                  />
                </Card>
              );
            })}
          </Space>
        </Form>
      </QueryState>
    </Drawer>
  );
}

export default function RolesPage() {
  const paging = usePaging();
  const q = useQuery({ queryKey: ['admin', 'roles', paging.params], queryFn: () => adminApi.listRoles(paging.params) });
  const [open, setOpen] = useState(false);
  const [roleId, setRoleId] = useState<string | null>(null);
  const columns: ColumnsType<Role> = [
    { title: 'Code', dataIndex: 'code' },
    { title: 'Name', dataIndex: 'name' },
    { title: 'Description', dataIndex: 'description' },
    { title: 'Type', dataIndex: 'is_system', render: (s: boolean) => (s ? <Tag>System</Tag> : <Tag color="blue">Custom</Tag>) },
    { title: '', key: 'a', render: (_, r) => <Button type="link" onClick={() => { setRoleId(r.id); setOpen(true); }}>Edit</Button> },
  ];
  return (
    <>
      <PageHeader
        title="Roles"
        extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => { setRoleId(null); setOpen(true); }}>New role</Button>}
      />
      <QueryState isLoading={false} error={q.error} onRetry={() => void q.refetch()}>
        <Table rowKey="id" loading={q.isLoading} columns={columns} dataSource={q.data?.items} pagination={paging.table(q.data?.total)} />
      </QueryState>
      <RoleDrawer roleId={roleId} open={open} onClose={() => setOpen(false)} />
    </>
  );
}
