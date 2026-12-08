import { useState } from 'react';
import { Alert, App, Button, Card, Col, Form, Input, InputNumber, Modal, Row, Select, Space, Switch, Table, Tag, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage } from '../../api/client';
import { flexApi } from '../../api/flex';
import type { KffSegment, KffSegmentValue, KffStructure } from '../../api/flex';
import { AccountInput } from '../../components/AccountInput';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';

const ACCOUNT_TYPES = ['ASSET', 'LIABILITY', 'EQUITY', 'REVENUE', 'EXPENSE'];
const QUALIFIERS = ['BALANCING', 'NATURAL_ACCOUNT', 'COST_CENTER', 'INTERCOMPANY'];

function FormModal<T extends object>({
  title, open, onClose, onSubmit, pending, error, children, initialValues,
}: {
  title: string; open: boolean; onClose: () => void; onSubmit: (v: T) => void; pending: boolean; error: unknown; children: React.ReactNode; initialValues?: Partial<T>;
}) {
  const [form] = Form.useForm<T>();
  return (
    <Modal title={title} open={open} onCancel={onClose} onOk={() => form.submit()} okButtonProps={{ loading: pending }} destroyOnHidden>
      {error !== null && error !== undefined && <Alert type="error" showIcon message={errorMessage(error)} style={{ marginBottom: 12 }} />}
      <Form form={form} layout="vertical" onFinish={onSubmit} disabled={pending} initialValues={initialValues} preserve={false}>
        {children}
      </Form>
    </Modal>
  );
}

function ValuesCard({ segment }: { segment: KffSegment }) {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const values = useQuery({ queryKey: ['kff', 'values', segment.id], queryFn: () => flexApi.segmentValues(segment.id) });
  const add = useMutation({
    mutationFn: (v: Partial<KffSegmentValue>) => flexApi.addSegmentValue(segment.id, v),
    onSuccess: () => {
      message.success('Value added');
      void qc.invalidateQueries({ queryKey: ['kff', 'values', segment.id] });
      setOpen(false);
    },
  });
  const columns: ColumnsType<KffSegmentValue> = [
    { title: 'Value', dataIndex: 'value' },
    { title: 'Description', dataIndex: 'description' },
    { title: 'Parent', dataIndex: 'parent_value' },
    { title: 'Account type', dataIndex: 'account_type' },
    { title: 'Summary', dataIndex: 'is_summary', render: (v: boolean) => (v ? 'Yes' : '') },
    { title: 'Posting', dataIndex: 'allow_posting', render: (v: boolean) => (v ? 'Yes' : 'No') },
    { title: 'Enabled', dataIndex: 'is_enabled', render: (v: boolean) => (v ? <Tag color="green">Yes</Tag> : <Tag>No</Tag>) },
  ];
  return (
    <Card size="small" title={`Values — ${segment.name}`} extra={<Button size="small" icon={<PlusOutlined />} onClick={() => { add.reset(); setOpen(true); }}>Add value</Button>}>
      <QueryState isLoading={false} error={values.error} onRetry={() => void values.refetch()}>
        <Table rowKey="id" size="small" loading={values.isLoading} columns={columns} dataSource={values.data?.items} pagination={{ pageSize: 20 }} />
      </QueryState>
      <FormModal<Partial<KffSegmentValue>>
        title="Add value" open={open} onClose={() => setOpen(false)} onSubmit={(v) => add.mutate(v)} pending={add.isPending} error={add.error}
        initialValues={{ allow_posting: true, is_enabled: true, is_summary: false }}
      >
        <Row gutter={12}>
          <Col span={10}><Form.Item name="value" label="Value" rules={[{ required: true, max: segment.value_length }]}><Input maxLength={segment.value_length} /></Form.Item></Col>
          <Col span={14}><Form.Item name="description" label="Description" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={12}><Form.Item name="parent_value" label="Parent value"><Input /></Form.Item></Col>
          <Col span={12}><Form.Item name="account_type" label="Account type"><Select allowClear options={ACCOUNT_TYPES.map((t) => ({ value: t, label: t }))} /></Form.Item></Col>
          <Col span={8}><Form.Item name="is_summary" label="Summary" valuePropName="checked"><Switch /></Form.Item></Col>
          <Col span={8}><Form.Item name="allow_posting" label="Allow posting" valuePropName="checked"><Switch /></Form.Item></Col>
          <Col span={8}><Form.Item name="is_enabled" label="Enabled" valuePropName="checked"><Switch /></Form.Item></Col>
        </Row>
      </FormModal>
    </Card>
  );
}

function StructureDetail({ structure }: { structure: KffStructure }) {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [segment, setSegment] = useState<KffSegment | null>(null);
  const [testAccount, setTestAccount] = useState('');
  const segments = [...(structure.segments ?? [])].sort((a, b) => a.segment_num - b.segment_num);
  const add = useMutation({
    mutationFn: (v: Omit<KffSegment, 'id' | 'structure_id'>) => flexApi.addSegment(structure.id, v),
    onSuccess: () => {
      message.success('Segment added');
      void qc.invalidateQueries({ queryKey: ['kff', 'structures'] });
      setOpen(false);
    },
  });
  const combo = useMutation({ mutationFn: () => flexApi.combination(structure.id, testAccount.split(structure.delimiter)) });
  const columns: ColumnsType<KffSegment> = [
    { title: '#', dataIndex: 'segment_num', width: 50 },
    { title: 'Code', dataIndex: 'code' },
    { title: 'Name', dataIndex: 'name' },
    { title: 'Qualifier', dataIndex: 'qualifier' },
    { title: 'Length', dataIndex: 'value_length' },
    { title: 'Required', dataIndex: 'is_required', render: (v: boolean) => (v ? 'Yes' : 'No') },
    { title: '', key: 'a', render: (_, s) => <Button type="link" onClick={() => setSegment(s)}>Values</Button> },
  ];
  return (
    <Space direction="vertical" style={{ width: '100%' }} size="middle">
      <Card
        size="small"
        title={`Segments — ${structure.name} (${structure.kff_code}/${structure.code}, delimiter “${structure.delimiter}”)`}
        extra={
          <Button size="small" icon={<PlusOutlined />} disabled={structure.is_frozen} onClick={() => { add.reset(); setOpen(true); }}>
            Add segment
          </Button>
        }
      >
        {structure.is_frozen && <Alert type="info" showIcon message="Structure is frozen: combinations exist, segments cannot change." style={{ marginBottom: 8 }} />}
        <Table rowKey="id" size="small" columns={columns} dataSource={segments} pagination={false} />
      </Card>
      {segment && <ValuesCard segment={segment} />}
      <Card size="small" title="Validate a combination">
        <Space wrap>
          <AccountInput structure={structure} value={testAccount} onChange={setTestAccount} style={{ width: 320 }} />
          <Button loading={combo.isPending} disabled={!testAccount} onClick={() => combo.mutate()}>Validate / create</Button>
        </Space>
        {combo.data && <Alert style={{ marginTop: 8 }} type="success" showIcon message={`Valid: ${combo.data.concatenated} (${combo.data.account_type ?? 'n/a'})`} />}
        {combo.error && <Alert style={{ marginTop: 8 }} type="error" showIcon message={errorMessage(combo.error)} />}
      </Card>
      <FormModal<Omit<KffSegment, 'id' | 'structure_id'>>
        title="Add segment" open={open} onClose={() => setOpen(false)} onSubmit={(v) => add.mutate(v)} pending={add.isPending} error={add.error}
        initialValues={{ segment_num: segments.length + 1, is_required: true, value_length: 4 }}
      >
        <Row gutter={12}>
          <Col span={6}><Form.Item name="segment_num" label="#" rules={[{ required: true }]}><InputNumber min={1} max={30} /></Form.Item></Col>
          <Col span={9}><Form.Item name="code" label="Code" rules={[{ required: true }]}><Input placeholder="COST_CENTER" /></Form.Item></Col>
          <Col span={9}><Form.Item name="name" label="Name" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={10}><Form.Item name="qualifier" label="Qualifier"><Select allowClear options={QUALIFIERS.map((q) => ({ value: q, label: q }))} /></Form.Item></Col>
          <Col span={7}><Form.Item name="value_length" label="Length" rules={[{ required: true }]}><InputNumber min={1} max={30} /></Form.Item></Col>
          <Col span={7}><Form.Item name="is_required" label="Required" valuePropName="checked"><Switch /></Form.Item></Col>
        </Row>
      </FormModal>
    </Space>
  );
}

export default function KffPage() {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const q = useQuery({ queryKey: ['kff', 'structures'], queryFn: () => flexApi.structures() });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const create = useMutation({
    mutationFn: flexApi.createStructure,
    onSuccess: (s) => {
      message.success('Structure created');
      void qc.invalidateQueries({ queryKey: ['kff', 'structures'] });
      setSelectedId(s.id);
      setOpen(false);
    },
  });
  const selected = q.data?.items.find((s) => s.id === selectedId) ?? null;
  const columns: ColumnsType<KffStructure> = [
    { title: 'KFF', dataIndex: 'kff_code' },
    { title: 'Code', dataIndex: 'code' },
    { title: 'Name', dataIndex: 'name' },
    { title: 'Delimiter', dataIndex: 'delimiter' },
    { title: 'Segments', key: 'n', render: (_, s) => s.segments?.length ?? '' },
    { title: 'Frozen', dataIndex: 'is_frozen', render: (v: boolean) => (v ? <Tag color="orange">Frozen</Tag> : '') },
  ];
  return (
    <>
      <PageHeader title="Key flexfields" extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => { create.reset(); setOpen(true); }}>New structure</Button>} />
      <QueryState isLoading={q.isLoading} error={q.error} onRetry={() => void q.refetch()}>
        <Table
          rowKey="id"
          size="small"
          columns={columns}
          dataSource={q.data?.items}
          pagination={false}
          rowSelection={{ type: 'radio', selectedRowKeys: selectedId ? [selectedId] : [], onChange: (keys) => setSelectedId(String(keys[0])) }}
          onRow={(r) => ({ onClick: () => setSelectedId(r.id) })}
          style={{ marginBottom: 16 }}
        />
        {selected ? <StructureDetail structure={selected} /> : <Typography.Text type="secondary">Select a structure to manage its segments and values.</Typography.Text>}
      </QueryState>
      <FormModal<{ kff_code: string; code: string; name: string; delimiter: string }>
        title="New structure" open={open} onClose={() => setOpen(false)} onSubmit={(v) => create.mutate(v)} pending={create.isPending} error={create.error}
        initialValues={{ kff_code: 'GL#', delimiter: '-' }}
      >
        <Form.Item name="kff_code" label="Key flexfield" rules={[{ required: true }]}><Select options={['GL#', 'ITEM_CAT', 'ASSET_KEY'].map((k) => ({ value: k, label: k }))} /></Form.Item>
        <Form.Item name="code" label="Structure code" rules={[{ required: true }]}><Input placeholder="CORP_COA" /></Form.Item>
        <Form.Item name="name" label="Name" rules={[{ required: true }]}><Input /></Form.Item>
        <Form.Item name="delimiter" label="Delimiter" rules={[{ required: true, len: 1 }]}><Input maxLength={1} style={{ width: 60 }} /></Form.Item>
      </FormModal>
    </>
  );
}
