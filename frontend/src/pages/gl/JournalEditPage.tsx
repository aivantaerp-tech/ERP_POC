import { useEffect, useMemo, useState } from 'react';
import {
  Alert, App, Button, Card, Col, DatePicker, Form, Image, Input, InputNumber, Row, Select, Space, Table, Tooltip, Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons';
import type { Dayjs } from 'dayjs';
import dayjs from 'dayjs';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { errorMessage, isApiError } from '../../api/client';
import { CURRENCIES, JOURNAL_CATEGORIES, glApi } from '../../api/gl';
import type { Journal, JournalInput } from '../../api/gl';
import type { Attributes } from '../../api/types';
import { useAuth } from '../../auth/useAuth';
import { P } from '../../auth/privileges';
import { AccountInput } from '../../components/AccountInput';
import { DynamicFlexFields, dffErrorsFromError, useFlexFields } from '../../components/flex';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { StatusTag } from '../../components/StatusTag';
import { formatMoney, fromIsoDate, toIsoDate } from '../../utils/format';
import { BalanceIndicator } from './BalanceIndicator';
import { computeTotals } from './balance';
import { useCoaStructure, useLedgers } from './hooks';

interface HeaderForm {
  ledger_id: string;
  name: string;
  description?: string;
  category_code: string;
  accounting_date: Dayjs;
  currency_code: string;
  exchange_rate: number;
}

interface LineDraft {
  key: string;
  account: string;
  entered_dr: number | null;
  entered_cr: number | null;
  description: string;
  attributes: Attributes;
}

let keySeq = 0;
const newLine = (): LineDraft => ({ key: `n${++keySeq}`, account: '', entered_dr: null, entered_cr: null, description: '', attributes: {} });

function lineError(l: LineDraft): string | null {
  if (!l.account) return 'Account is required';
  const dr = l.entered_dr ?? 0;
  const cr = l.entered_cr ?? 0;
  if ((dr > 0) === (cr > 0)) return 'Enter either a debit or a credit';
  return null;
}

function QrImage({ id }: { id: string }) {
  const q = useQuery({ queryKey: ['gl', 'journals', id, 'qr'], queryFn: () => glApi.qr(id), staleTime: Infinity });
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!q.data) return;
    const u = URL.createObjectURL(q.data);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [q.data]);
  if (q.isLoading) return <Typography.Text type="secondary">Loading QR…</Typography.Text>;
  if (q.isError || !url) return <Typography.Text type="secondary">QR unavailable</Typography.Text>;
  return <Image src={url} width={128} alt="Journal QR code" />;
}

export default function JournalEditPage() {
  const { id } = useParams<{ id: string }>();
  const isNew = !id;
  const nav = useNavigate();
  const qc = useQueryClient();
  const { message, modal } = App.useApp();
  const { can } = useAuth();
  const [form] = Form.useForm<HeaderForm>();
  const ledgerId = Form.useWatch('ledger_id', form) as string | undefined;
  const categoryCode = Form.useWatch('category_code', form) as string | undefined;
  const currency = Form.useWatch('currency_code', form) as string | undefined;

  const ledgers = useLedgers();
  const ledger = ledgers.data?.items.find((l) => l.id === ledgerId);
  const coa = useCoaStructure(ledger?.coa_structure_id);
  const journal = useQuery({ queryKey: ['gl', 'journals', id], queryFn: () => glApi.journal(id ?? ''), enabled: !isNew });

  const [attrs, setAttrs] = useState<Attributes>({});
  const [lines, setLines] = useState<LineDraft[]>(() => [newLine(), newLine()]);
  const [expanded, setExpanded] = useState<string[]>([]);
  const [showAll, setShowAll] = useState(false);
  const [dirty, setDirty] = useState(isNew);
  const headerFlex = useFlexFields('gl.journal_header', categoryCode);
  const lineFlex = useFlexFields('gl.journal_line');

  // Load server data into the form.
  useEffect(() => {
    const j = journal.data;
    if (!j) return;
    form.setFieldsValue({
      ledger_id: j.ledger_id,
      name: j.name,
      description: j.description ?? undefined,
      category_code: j.category_code,
      accounting_date: fromIsoDate(j.accounting_date) ?? dayjs(),
      currency_code: j.currency_code,
      exchange_rate: Number(j.exchange_rate),
    });
    setAttrs(j.attributes ?? {});
    setLines(
      (j.lines ?? []).map((l, i) => ({
        key: l.id ?? `s${i}`,
        account: l.account,
        entered_dr: l.entered_dr === null ? null : Number(l.entered_dr),
        entered_cr: l.entered_cr === null ? null : Number(l.entered_cr),
        description: l.description ?? '',
        attributes: l.attributes ?? {},
      })),
    );
    setDirty(false);
  }, [journal.data, form]);

  const status = journal.data?.status ?? 'DRAFT';
  const editable = (status === 'DRAFT' || status === 'REJECTED') && can(P.JOURNAL_CREATE);

  const save = useMutation({
    mutationFn: (body: JournalInput) => (isNew ? glApi.createJournal(body) : glApi.updateJournal(id ?? '', body)),
    onSuccess: (j: Journal) => {
      message.success(`Journal ${j.journal_no ?? ''} saved`);
      setDirty(false);
      void qc.invalidateQueries({ queryKey: ['gl', 'journals'] });
      if (isNew) nav(`/gl/journals/${j.id}`, { replace: true });
    },
    onError: (e) => {
      if (isApiError(e) && e.code === 'DFF_INVALID') {
        setShowAll(true);
        setExpanded(lines.map((l) => l.key));
      }
    },
  });

  const action = useMutation({
    mutationFn: async (a: { kind: 'submit' | 'post' | 'reverse'; date?: string }) => {
      if (a.kind === 'submit') return glApi.submit(id ?? '');
      if (a.kind === 'post') return glApi.post(id ?? '');
      return glApi.reverse(id ?? '', a.date ?? toIsoDate(dayjs()) ?? '');
    },
    onSuccess: (j, a) => {
      void qc.invalidateQueries({ queryKey: ['gl', 'journals'] });
      if (a.kind === 'reverse' && j?.id) {
        message.success(`Reversal ${j.journal_no} created`);
        nav(`/gl/journals/${j.id}`);
      } else {
        message.success(a.kind === 'submit' ? 'Journal submitted' : 'Journal posted');
      }
    },
    onError: (e) => message.error(errorMessage(e)),
  });

  const totals = computeTotals(lines);
  const lineErrors = useMemo(() => lines.map((l) => (showAll ? lineError(l) : null)), [lines, showAll]);
  const lineDffErrors = useMemo(() => lines.map((_, i) => dffErrorsFromError(save.error, `lines[${i}]`)), [lines, save.error]);

  const updateLine = (key: string, patch: Partial<LineDraft>) => {
    setLines((ls) => ls.map((l) => (l.key === key ? { ...l, ...patch } : l)));
    setDirty(true);
  };

  const onSave = async () => {
    setShowAll(true);
    let header: HeaderForm;
    try {
      header = await form.validateFields();
    } catch {
      return;
    }
    const bad = lines.filter((l) => lineError(l));
    const headerDff = headerFlex.validate(attrs);
    const lineDffBad = lines.filter((l) => Object.keys(lineFlex.validate(l.attributes)).length > 0);
    if (lines.length === 0) {
      message.error('Add at least one line');
      return;
    }
    if (bad.length || Object.keys(headerDff).length || lineDffBad.length) {
      if (lineDffBad.length) setExpanded((e) => [...new Set([...e, ...lineDffBad.map((l) => l.key)])]);
      message.error('Please fix the highlighted fields');
      return;
    }
    save.mutate({
      ledger_id: header.ledger_id,
      name: header.name,
      description: header.description ?? null,
      category_code: header.category_code,
      accounting_date: toIsoDate(header.accounting_date) ?? '',
      currency_code: header.currency_code,
      exchange_rate: header.exchange_rate,
      attributes: attrs,
      lines: lines.map((l) => ({
        account: l.account,
        entered_dr: l.entered_dr || null,
        entered_cr: l.entered_cr || null,
        description: l.description || null,
        attributes: l.attributes,
      })),
      row_version: journal.data?.row_version,
    });
  };

  const onReverse = () => {
    let date: Dayjs | null = dayjs();
    modal.confirm({
      title: 'Reverse journal',
      content: (
        <Form layout="vertical" component="div">
          <Form.Item label="Reversal accounting date">
            <DatePicker defaultValue={date} onChange={(d) => { date = d; }} />
          </Form.Item>
        </Form>
      ),
      onOk: () => action.mutateAsync({ kind: 'reverse', date: toIsoDate(date) ?? undefined }),
    });
  };

  const columns: ColumnsType<LineDraft> = [
    { title: '#', key: 'n', width: 48, render: (_, __, i) => i + 1 },
    {
      title: 'Account',
      key: 'account',
      width: 280,
      render: (_, l, i) => (
        <Tooltip title={lineErrors[i] === 'Account is required' ? lineErrors[i] : undefined}>
          <AccountInput
            structure={coa.data}
            value={l.account}
            disabled={!editable}
            status={lineErrors[i] === 'Account is required' ? 'error' : undefined}
            onChange={(v) => updateLine(l.key, { account: v })}
            style={{ width: '100%' }}
          />
        </Tooltip>
      ),
    },
    {
      title: 'Debit',
      key: 'dr',
      width: 150,
      render: (_, l, i) => (
        <InputNumber<number>
          aria-label={`Debit line ${i + 1}`}
          style={{ width: '100%' }}
          min={0}
          precision={2}
          disabled={!editable}
          status={lineErrors[i] && lineErrors[i] !== 'Account is required' ? 'error' : undefined}
          value={l.entered_dr}
          onChange={(v) => updateLine(l.key, { entered_dr: v, ...(v ? { entered_cr: null } : {}) })}
        />
      ),
    },
    {
      title: 'Credit',
      key: 'cr',
      width: 150,
      render: (_, l, i) => (
        <InputNumber<number>
          aria-label={`Credit line ${i + 1}`}
          style={{ width: '100%' }}
          min={0}
          precision={2}
          disabled={!editable}
          status={lineErrors[i] && lineErrors[i] !== 'Account is required' ? 'error' : undefined}
          value={l.entered_cr}
          onChange={(v) => updateLine(l.key, { entered_cr: v, ...(v ? { entered_dr: null } : {}) })}
        />
      ),
    },
    {
      title: 'Description',
      key: 'desc',
      render: (_, l) => <Input value={l.description} disabled={!editable} onChange={(e) => updateLine(l.key, { description: e.target.value })} />,
    },
    {
      title: '',
      key: 'del',
      width: 48,
      render: (_, l) =>
        editable && (
          <Button
            type="text"
            danger
            aria-label="Remove line"
            icon={<DeleteOutlined />}
            onClick={() => {
              setLines((ls) => ls.filter((x) => x.key !== l.key));
              setDirty(true);
            }}
          />
        ),
    },
  ];

  const busy = save.isPending || action.isPending;
  const title = isNew ? 'New journal' : `Journal ${journal.data?.journal_no ?? ''}`;

  return (
    <QueryState isLoading={!isNew && journal.isLoading} error={journal.error} onRetry={() => void journal.refetch()}>
      <PageHeader
        title={
          <Space>
            {title}
            {!isNew && <StatusTag status={status} />}
          </Space>
        }
        extra={
          <>
            <Link to="/gl/journals"><Button>Back</Button></Link>
            {editable && (
              <Button type="primary" loading={save.isPending} disabled={busy} onClick={() => void onSave()}>
                Save
              </Button>
            )}
            {!isNew && editable && (
              <Tooltip title={dirty ? 'Save changes first' : !totals.balanced ? 'Journal is out of balance' : undefined}>
                <Button disabled={busy || dirty || !totals.balanced} loading={action.isPending && action.variables?.kind === 'submit'} onClick={() => action.mutate({ kind: 'submit' })}>
                  Submit
                </Button>
              </Tooltip>
            )}
            {!isNew && status === 'APPROVED' && can(P.JOURNAL_POST) && (
              <Button type="primary" disabled={busy} loading={action.isPending && action.variables?.kind === 'post'} onClick={() => action.mutate({ kind: 'post' })}>
                Post
              </Button>
            )}
            {!isNew && status === 'POSTED' && can(P.JOURNAL_POST) && (
              <Button danger disabled={busy} onClick={onReverse}>
                Reverse
              </Button>
            )}
          </>
        }
      />
      {save.error && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 16 }}
          message={isApiError(save.error) && save.error.code === 'STALE_ROW' ? 'This journal was changed by someone else. Reload to see the latest version.' : errorMessage(save.error)}
          action={isApiError(save.error) && save.error.code === 'STALE_ROW' ? <Button size="small" onClick={() => { save.reset(); void journal.refetch(); }}>Reload</Button> : undefined}
        />
      )}
      {!editable && !isNew && <Alert type="info" showIcon style={{ marginBottom: 16 }} message={`This journal is ${status.replace(/_/g, ' ').toLowerCase()} and cannot be edited.`} />}
      <Row gutter={16}>
        <Col xs={24} xl={journal.data ? 20 : 24}>
          <Card title="Header" size="small" style={{ marginBottom: 16 }}>
            <Form<HeaderForm>
              form={form}
              layout="vertical"
              disabled={!editable || busy}
              onValuesChange={() => setDirty(true)}
              initialValues={{ accounting_date: dayjs(), currency_code: 'USD', exchange_rate: 1, category_code: 'ADJUSTMENT' }}
            >
              <Row gutter={16}>
                <Col xs={24} md={8}>
                  <Form.Item name="ledger_id" label="Ledger" rules={[{ required: true }]}>
                    <Select
                      loading={ledgers.isLoading}
                      onChange={(v: string) => {
                        const l = ledgers.data?.items.find((x) => x.id === v);
                        if (l && isNew) form.setFieldValue('currency_code', l.currency_code);
                      }}
                      options={ledgers.data?.items.map((l) => ({ value: l.id, label: `${l.code} — ${l.name}` }))}
                    />
                  </Form.Item>
                </Col>
                <Col xs={24} md={8}><Form.Item name="name" label="Name" rules={[{ required: true }]}><Input /></Form.Item></Col>
                <Col xs={24} md={8}>
                  <Form.Item name="category_code" label="Category" rules={[{ required: true }]}>
                    <Select options={JOURNAL_CATEGORIES.map((c) => ({ value: c, label: c }))} />
                  </Form.Item>
                </Col>
                <Col xs={24} md={8}><Form.Item name="accounting_date" label="Accounting date" rules={[{ required: true }]}><DatePicker style={{ width: '100%' }} /></Form.Item></Col>
                <Col xs={12} md={8}>
                  <Form.Item name="currency_code" label="Currency" rules={[{ required: true }]}>
                    <Select options={CURRENCIES.map((c) => ({ value: c, label: c }))} />
                  </Form.Item>
                </Col>
                <Col xs={12} md={8}>
                  <Form.Item name="exchange_rate" label="Exchange rate" rules={[{ required: true }]}>
                    <InputNumber<number> min={0.0000000001} style={{ width: '100%' }} disabled={!editable || currency === ledger?.currency_code} />
                  </Form.Item>
                </Col>
                <Col span={24}><Form.Item name="description" label="Description"><Input.TextArea rows={2} /></Form.Item></Col>
              </Row>
            </Form>
            <DynamicFlexFields
              entityCode="gl.journal_header"
              contextCode={categoryCode}
              value={attrs}
              onChange={(a) => { setAttrs(a); setDirty(true); }}
              disabled={!editable || busy}
              showAllErrors={showAll}
              serverErrors={dffErrorsFromError(save.error)}
              applyDefaults={isNew}
              columns={3}
            />
          </Card>
        </Col>
        {journal.data && (
          <Col xs={24} xl={4}>
            <Card size="small" title="Document" style={{ marginBottom: 16 }}>
              <Space direction="vertical">
                <QrImage id={journal.data.id} />
                {journal.data.wf_instance_id && <Link to={`/workflow/instances/${journal.data.wf_instance_id}`}>Approval history</Link>}
                {journal.data.reversal_of_id && <Link to={`/gl/journals/${journal.data.reversal_of_id}`}>Reversal of…</Link>}
              </Space>
            </Card>
          </Col>
        )}
      </Row>
      <Card
        title="Lines"
        size="small"
        extra={editable && <Button icon={<PlusOutlined />} onClick={() => { setLines((ls) => [...ls, newLine()]); setDirty(true); }}>Add line</Button>}
      >
        <Table<LineDraft>
          rowKey="key"
          size="small"
          columns={columns}
          dataSource={lines}
          pagination={false}
          scroll={{ x: 900 }}
          expandable={{
            expandedRowKeys: expanded,
            onExpandedRowsChange: (keys) => setExpanded(keys.map(String)),
            rowExpandable: () => lineFlex.fields.length > 0,
            expandedRowRender: (l, i) => (
              <DynamicFlexFields
                entityCode="gl.journal_line"
                value={l.attributes}
                onChange={(a) => updateLine(l.key, { attributes: a })}
                disabled={!editable || busy}
                showAllErrors={showAll}
                serverErrors={lineDffErrors[i]}
                applyDefaults={editable}
                columns={4}
              />
            ),
          }}
          summary={() => (
            <Table.Summary.Row>
              <Table.Summary.Cell index={0} colSpan={3}><strong>Total</strong></Table.Summary.Cell>
              <Table.Summary.Cell index={3}><strong>{formatMoney(totals.dr)}</strong></Table.Summary.Cell>
              <Table.Summary.Cell index={4}><strong>{formatMoney(totals.cr)}</strong></Table.Summary.Cell>
              <Table.Summary.Cell index={5} colSpan={2} />
            </Table.Summary.Row>
          )}
        />
        {showAll && lineErrors.some(Boolean) && (
          <Alert
            type="error"
            showIcon
            style={{ marginTop: 8 }}
            message={lineErrors.map((e, i) => (e ? `Line ${i + 1}: ${e}` : null)).filter(Boolean).join(' · ')}
          />
        )}
        <div style={{ marginTop: 16 }}>
          <BalanceIndicator lines={lines} currency={currency} />
        </div>
      </Card>
    </QueryState>
  );
}
