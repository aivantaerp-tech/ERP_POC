import { Button, Card, Select, Space, Table } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { PlusOutlined } from '@ant-design/icons';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { JOURNAL_STATUSES, glApi, periodIdOf } from '../../api/gl';
import type { Journal, JournalStatus } from '../../api/gl';
import { RequirePrivilege } from '../../auth/RequirePrivilege';
import { P } from '../../auth/privileges';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { StatusTag } from '../../components/StatusTag';
import { formatMoney } from '../../utils/format';
import { usePaging } from '../../utils/pagination';
import { useLedgers, usePeriods } from './hooks';

export default function JournalsPage() {
  const [sp, setSp] = useSearchParams();
  const ledgerId = sp.get('ledger_id') ?? undefined;
  const periodId = sp.get('period_id') ?? undefined;
  const status = (sp.get('status') ?? undefined) as JournalStatus | undefined;
  const paging = usePaging();
  const ledgers = useLedgers();
  const periods = usePeriods(ledgerId);

  const setParam = (k: string, v: string | undefined) => {
    const next = new URLSearchParams(sp);
    if (v) next.set(k, v);
    else next.delete(k);
    if (k === 'ledger_id') next.delete('period_id');
    setSp(next, { replace: true });
    paging.reset();
  };

  const q = useQuery({
    queryKey: ['gl', 'journals', { ledgerId, periodId, status }, paging.params],
    queryFn: () => glApi.journals({ ledger_id: ledgerId, period_id: periodId, status, ...paging.params }),
  });

  const ledgerName = (id: string) => ledgers.data?.items.find((l) => l.id === id)?.code ?? '';
  const columns: ColumnsType<Journal> = [
    { title: 'Journal #', dataIndex: 'journal_no', render: (v: string, r) => <Link to={`/gl/journals/${r.id}`}>{v}</Link> },
    { title: 'Name', dataIndex: 'name' },
    { title: 'Ledger', dataIndex: 'ledger_id', render: ledgerName },
    { title: 'Period', dataIndex: 'period_name' },
    { title: 'Date', dataIndex: 'accounting_date' },
    { title: 'Category', dataIndex: 'category_code' },
    { title: 'Currency', dataIndex: 'currency_code' },
    { title: 'Debit', dataIndex: 'total_dr', align: 'right', render: formatMoney },
    { title: 'Credit', dataIndex: 'total_cr', align: 'right', render: formatMoney },
    { title: 'Status', dataIndex: 'status', render: (s: string) => <StatusTag status={s} /> },
  ];

  return (
    <>
      <PageHeader
        title="Journals"
        extra={
          <RequirePrivilege code={P.JOURNAL_CREATE}>
            <Link to="/gl/journals/new">
              <Button type="primary" icon={<PlusOutlined />}>New journal</Button>
            </Link>
          </RequirePrivilege>
        }
      />
      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap>
          <Select
            placeholder="Ledger"
            allowClear
            style={{ width: 220 }}
            loading={ledgers.isLoading}
            value={ledgerId}
            onChange={(v) => setParam('ledger_id', v)}
            options={ledgers.data?.items.map((l) => ({ value: l.id, label: `${l.code} — ${l.name}` }))}
          />
          <Select
            placeholder="Period"
            allowClear
            style={{ width: 160 }}
            disabled={!ledgerId}
            loading={periods.isLoading && !!ledgerId}
            value={periodId}
            onChange={(v) => setParam('period_id', v)}
            options={periods.data?.map((p) => ({ value: periodIdOf(p), label: p.name }))}
          />
          <Select
            placeholder="Status"
            allowClear
            style={{ width: 180 }}
            value={status}
            onChange={(v) => setParam('status', v)}
            options={JOURNAL_STATUSES.map((s) => ({ value: s, label: s.replace(/_/g, ' ') }))}
          />
        </Space>
      </Card>
      <QueryState isLoading={false} error={q.error} onRetry={() => void q.refetch()}>
        <Table rowKey="id" size="small" loading={q.isLoading} columns={columns} dataSource={q.data?.items} pagination={paging.table(q.data?.total)} scroll={{ x: true }} />
      </QueryState>
    </>
  );
}
