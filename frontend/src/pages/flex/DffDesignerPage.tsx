import { useMemo, useState } from 'react';
import { Alert, App, Button, Card, Col, Drawer, Form, Input, InputNumber, Row, Select, Space, Switch, Table, Tag } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage } from '../../api/client';
import { flexApi, itemsOf } from '../../api/flex';
import type { FlexDataType, FlexField, FlexFieldInput } from '../../api/flex';
import type { Attributes } from '../../api/types';
import { DynamicFlexFields } from '../../components/flex';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';

const TYPES: FlexDataType[] = ['TEXT', 'NUMBER', 'DATE', 'BOOLEAN', 'LOOKUP', 'REFERENCE'];

type FieldForm = Omit<FlexFieldInput, 'entity_code'>;

function FieldDrawer({ entityCode, field, open, onClose }: { entityCode: string; field: FlexField | null; open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { message } = App.useApp();
  const [form] = Form.useForm<FieldForm>();
  const dataType = Form.useWatch('data_type', form) as FlexDataType | undefined;
  const lookups = useQuery({ queryKey: ['lookups', 'types'], queryFn: flexApi.lookups, enabled: open });
  const save = useMutation({
    mutationFn: (v: FieldForm) => {
      const body = { ...v, entity_code: entityCode };
      return field ? flexApi.updateField(field.id, body) : flexApi.createField(body);
    },
    onSuccess: () => {
      message.success('Field saved — it now appears on every form for this entity');
      void qc.invalidateQueries({ queryKey: ['flex', 'fields'] });
      onClose();
    },
  });
  return (
    <Drawer
      title={field ? `Edit ${field.field_code}` : `New field on ${entityCode}`}
      open={open}
      onClose={onClose}
      width={560}
      destroyOnHidden
      afterOpenChange={(o) => {
        if (!o) return;
        save.reset();
        form.resetFields();
        if (field) form.setFieldsValue(field);
      }}
      extra={<Button type="primary" loading={save.isPending} onClick={() => form.submit()}>Save</Button>}
    >
      {save.error && <Alert type="error" showIcon message={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
      <Form
        form={form}
        layout="vertical"
        disabled={save.isPending}
        onFinish={(v) => save.mutate(v)}
        initialValues={{ context_code: 'GLOBAL', data_type: 'TEXT', is_required: false, is_enabled: true, is_searchable: false, display_order: 10 }}
      >
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="field_code" label="Field code" rules={[{ required: true, pattern: /^[a-z][a-z0-9_]{0,62}$/, message: 'lower_snake_case, starts with a letter' }]}>
              <Input disabled={!!field} />
            </Form.Item>
          </Col>
          <Col span={12}><Form.Item name="label" label="Label" rules={[{ required: true }]}><Input /></Form.Item></Col>
          <Col span={12}>
            <Form.Item name="data_type" label="Data type" rules={[{ required: true }]}>
              <Select disabled={!!field} options={TYPES.map((t) => ({ value: t, label: t }))} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="context_code" label="Context" tooltip="GLOBAL = always shown; otherwise only when the entity's context column equals this value" rules={[{ required: true }]}>
              <Input disabled={!!field} />
            </Form.Item>
          </Col>
          {dataType === 'LOOKUP' && (
            <Col span={24}>
              <Form.Item name="lookup_type_code" label="Lookup type" rules={[{ required: true }]}>
                <Select disabled={!!field} loading={lookups.isLoading} showSearch optionFilterProp="label" options={lookups.data?.items.map((l) => ({ value: l.code, label: `${l.name} (${l.code})` }))} />
              </Form.Item>
            </Col>
          )}
          {dataType === 'REFERENCE' && (
            <Col span={24}><Form.Item name="ref_entity" label="Referenced entity" rules={[{ required: true }]}><Input placeholder="fnd.organization" /></Form.Item></Col>
          )}
          {(dataType === 'TEXT' || dataType === 'REFERENCE') && (
            <>
              <Col span={8}><Form.Item name="max_length" label="Max length"><InputNumber min={1} style={{ width: '100%' }} /></Form.Item></Col>
              <Col span={16}>
                <Form.Item
                  name="regex"
                  label="Regex"
                  rules={[{ validator: (_, v: string | undefined) => { if (!v) return Promise.resolve(); try { new RegExp(v); return Promise.resolve(); } catch { return Promise.reject(new Error('Invalid regular expression')); } } }]}
                >
                  <Input placeholder="^[A-Z]{3}-\d+$" />
                </Form.Item>
              </Col>
            </>
          )}
          {dataType === 'NUMBER' && (
            <>
              <Col span={12}><Form.Item name="min_value" label="Min value"><InputNumber style={{ width: '100%' }} /></Form.Item></Col>
              <Col span={12}><Form.Item name="max_value" label="Max value"><InputNumber style={{ width: '100%' }} /></Form.Item></Col>
            </>
          )}
          <Col span={12}><Form.Item name="default_value" label="Default value"><Input /></Form.Item></Col>
          <Col span={12}><Form.Item name="display_order" label="Display order"><InputNumber style={{ width: '100%' }} /></Form.Item></Col>
          <Col span={8}><Form.Item name="is_required" label="Required" valuePropName="checked"><Switch /></Form.Item></Col>
          <Col span={8}><Form.Item name="is_enabled" label="Enabled" valuePropName="checked"><Switch /></Form.Item></Col>
          <Col span={8}><Form.Item name="is_searchable" label="Searchable" valuePropName="checked"><Switch /></Form.Item></Col>
        </Row>
      </Form>
    </Drawer>
  );
}

export default function DffDesignerPage() {
  const qc = useQueryClient();
  const { message, modal } = App.useApp();
  const entities = useQuery({ queryKey: ['flex', 'entities'], queryFn: flexApi.entities });
  const [entityCode, setEntityCode] = useState<string | null>(null);
  const current = entityCode ?? entities.data?.items[0]?.entity_code ?? null;
  const fields = useQuery({
    queryKey: ['flex', 'fields', 'designer', current],
    queryFn: () => flexApi.fields(current ?? '', undefined, true),
    select: itemsOf,
    enabled: !!current,
  });
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<FlexField | null>(null);
  const [previewCtx, setPreviewCtx] = useState<string>('');
  const [preview, setPreview] = useState<Attributes>({});
  const contexts = useMemo(() => [...new Set((fields.data ?? []).map((f) => f.context_code).filter((c) => c !== 'GLOBAL'))], [fields.data]);

  const disable = useMutation({
    mutationFn: (f: FlexField) => flexApi.deleteField(f.id),
    onSuccess: () => {
      message.success('Field removed (or disabled, if values exist)');
      void qc.invalidateQueries({ queryKey: ['flex', 'fields'] });
    },
    onError: (e) => message.error(errorMessage(e)),
  });

  const columns: ColumnsType<FlexField> = [
    { title: 'Order', dataIndex: 'display_order', width: 70 },
    { title: 'Code', dataIndex: 'field_code' },
    { title: 'Label', dataIndex: 'label' },
    { title: 'Type', dataIndex: 'data_type' },
    { title: 'Context', dataIndex: 'context_code' },
    { title: 'Required', dataIndex: 'is_required', render: (v: boolean) => (v ? 'Yes' : '') },
    { title: 'Status', dataIndex: 'is_enabled', render: (v: boolean) => (v ? <Tag color="green">Enabled</Tag> : <Tag>Disabled</Tag>) },
    {
      title: '',
      key: 'a',
      render: (_, f) => (
        <Space size={0}>
          <Button type="link" onClick={() => { setEditing(f); setOpen(true); }}>Edit</Button>
          {f.is_enabled && (
            <Button
              type="link"
              danger
              disabled={disable.isPending}
              onClick={() => modal.confirm({ title: `Remove ${f.field_code}?`, content: 'If any record has a value, the field is disabled instead of deleted.', onOk: () => disable.mutateAsync(f) })}
            >
              Disable
            </Button>
          )}
        </Space>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        title="Descriptive flexfields"
        extra={
          <>
            <Select
              style={{ width: 260 }}
              loading={entities.isLoading}
              value={current ?? undefined}
              onChange={(v) => { setEntityCode(v); setPreview({}); setPreviewCtx(''); }}
              options={entities.data?.items.map((e) => ({ value: e.entity_code, label: `${e.description ?? e.entity_code} (${e.entity_code})` }))}
            />
            <Button type="primary" icon={<PlusOutlined />} disabled={!current} onClick={() => { setEditing(null); setOpen(true); }}>Add field</Button>
          </>
        }
      />
      <QueryState isLoading={entities.isLoading} error={entities.error ?? fields.error} onRetry={() => void fields.refetch()}>
        <Table rowKey="id" size="small" loading={fields.isLoading} columns={columns} dataSource={fields.data} pagination={false} />
        {current && (
          <Card
            size="small"
            title="Live preview"
            style={{ marginTop: 16 }}
            extra={
              <Select
                style={{ width: 200 }}
                placeholder="Context"
                allowClear
                value={previewCtx || undefined}
                onChange={(v) => setPreviewCtx(v ?? '')}
                options={contexts.map((c) => ({ value: c, label: c }))}
              />
            }
          >
            <DynamicFlexFields entityCode={current} contextCode={previewCtx || null} value={preview} onChange={setPreview} showAllErrors />
          </Card>
        )}
      </QueryState>
      {current && <FieldDrawer entityCode={current} field={editing} open={open} onClose={() => setOpen(false)} />}
    </>
  );
}
