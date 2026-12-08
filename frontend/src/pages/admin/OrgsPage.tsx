import { useState } from 'react';
import { Alert, App, Button, Col, Drawer, Form, Input, Row, Select, Switch, Table, Tag } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage } from '../../api/client';
import { ORG_TYPES, orgApi } from '../../api/orgs';
import type { Organization, OrganizationInput, OrgType } from '../../api/orgs';
import type { Attributes } from '../../api/types';
import { DynamicFlexFields, dffErrorsFromError, useFlexFields } from '../../components/flex';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { CURRENCIES } from '../../api/gl';
import { usePaging } from '../../utils/pagination';

type OrgForm = Omit<OrganizationInput, 'attributes' | 'row_version'>;

function OrgDrawer({ org, open, onClose, all }: { org: Organization | null; open: boolean; onClose: () => void; all: Organization[] }) {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const [form] = Form.useForm<OrgForm>();
  const orgType = Form.useWatch('org_type', form) as OrgType | undefined;
  const [attrs, setAttrs] = useState<Attributes>({});
  const [showAll, setShowAll] = useState(false);
  const flex = useFlexFields('fnd.organization', orgType);

  const save = useMutation({
    mutationFn: (v: OrgForm) => {
      const body = { ...v, attributes: attrs };
      return org ? orgApi.update(org.id, { ...body, row_version: org.row_version }) : orgApi.create(body);
    },
    onSuccess: () => {
      message.success('Organization saved');
      void qc.invalidateQueries({ queryKey: ['orgs'] });
      onClose();
    },
  });

  const onFinish = (v: OrgForm) => {
    setShowAll(true);
    if (Object.keys(flex.validate(attrs)).length > 0) return;
    save.mutate(v);
  };

  return (
    <Drawer
      title={org ? `Edit ${org.code}` : 'New organization'}
      open={open}
      onClose={onClose}
      width={640}
      destroyOnHidden
      afterOpenChange={(o) => {
        if (!o) return;
        form.resetFields();
        save.reset();
        setShowAll(false);
        setAttrs(org?.attributes ?? {});
        if (org) form.setFieldsValue(org);
      }}
      extra={<Button type="primary" loading={save.isPending} onClick={() => form.submit()}>Save</Button>}
    >
      {save.error && <Alert type="error" showIcon message={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
      <Form form={form} layout="vertical" onFinish={onFinish} disabled={save.isPending} initialValues={{ is_active: true, org_type: 'LEGAL_ENTITY' }}>
        <Row gutter={16}>
          <Col span={12}><Form.Item name="code" label="Code" rules={[{ required: true }]}><Input disabled={!!org} /></Form.Item></Col>
          <Col span={12}><Form.Item name="name" label="Name" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={12}>
            <Form.Item name="org_type" label="Type" rules={[{ required: true }]}>
              <Select options={ORG_TYPES.map((t) => ({ value: t, label: t.replace(/_/g, ' ') }))} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="parent_id" label="Parent">
              <Select allowClear showSearch optionFilterProp="label" options={all.filter((o) => o.id !== org?.id).map((o) => ({ value: o.id, label: `${o.code} — ${o.name}` }))} />
            </Form.Item>
          </Col>
          <Col span={8}><Form.Item name="currency_code" label="Currency"><Select allowClear options={CURRENCIES.map((c) => ({ value: c, label: c }))} /></Form.Item></Col>
          <Col span={8}><Form.Item name="country_code" label="Country" rules={[{ len: 2 }]}><Input maxLength={2} /></Form.Item></Col>
          <Col span={8}><Form.Item name="tax_reg_no" label="Tax reg. no"><Input /></Form.Item></Col>
          <Col span={8}><Form.Item name="is_active" label="Active" valuePropName="checked"><Switch /></Form.Item></Col>
        </Row>
      </Form>
      <DynamicFlexFields
        title="Additional information"
        entityCode="fnd.organization"
        contextCode={orgType}
        value={attrs}
        onChange={setAttrs}
        showAllErrors={showAll}
        serverErrors={dffErrorsFromError(save.error)}
        disabled={save.isPending}
        applyDefaults={!org}
      />
    </Drawer>
  );
}

export default function OrgsPage() {
  const paging = usePaging(100);
  const q = useQuery({ queryKey: ['orgs', paging.params], queryFn: () => orgApi.list(paging.params) });
  const [open, setOpen] = useState(false);
  const [org, setOrg] = useState<Organization | null>(null);
  const columns: ColumnsType<Organization> = [
    { title: 'Code', dataIndex: 'code' },
    { title: 'Name', dataIndex: 'name' },
    { title: 'Type', dataIndex: 'org_type', render: (t: string) => t.replace(/_/g, ' ') },
    { title: 'Parent', dataIndex: 'parent_id', render: (p: string | null) => q.data?.items.find((o) => o.id === p)?.code ?? '' },
    { title: 'Currency', dataIndex: 'currency_code' },
    { title: 'Active', dataIndex: 'is_active', render: (a: boolean) => (a ? <Tag color="green">Yes</Tag> : <Tag>No</Tag>) },
    { title: '', key: 'a', render: (_, o) => <Button type="link" onClick={() => { setOrg(o); setOpen(true); }}>Edit</Button> },
  ];
  return (
    <>
      <PageHeader title="Organizations" extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => { setOrg(null); setOpen(true); }}>New organization</Button>} />
      <QueryState isLoading={false} error={q.error} onRetry={() => void q.refetch()}>
        <Table rowKey="id" loading={q.isLoading} columns={columns} dataSource={q.data?.items} pagination={paging.table(q.data?.total)} />
      </QueryState>
      <OrgDrawer org={org} open={open} onClose={() => setOpen(false)} all={q.data?.items ?? []} />
    </>
  );
}
