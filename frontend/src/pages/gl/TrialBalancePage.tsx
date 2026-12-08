import { App, Button, Card, Select, Space, Table, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { DownloadOutlined } from '@ant-design/icons';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { errorMessage, saveBlob } from '../../api/client';
import { itemsOf } from '../../api/flex';
import { glApi, periodIdOf } from '../../api/gl';
import type { TrialBalanceRow } from '../../api/gl';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { formatMoney, round2 } from '../../utils/format';
import { useLedgers, usePeriods } from './hooks';

type Fmt = 'csv' | 'xlsx' | 'pdf';

export default function TrialBalancePage() {
  const { message } = App.useApp();
  const [sp, setSp] = useSearchParams();
  const ledgerId = sp.get('ledger_id') ?? undefined;
  const periodId = sp.get('period_id') ?? undefined;
  const ledgers = useLedgers();
  const periods = usePeriods(ledgerId);
  const ready = !!ledgerId && !!periodId;

  const q = useQuery({
    queryKey: ['gl', 'tb', ledgerId, periodId],
    queryFn: () => glApi.trialBalance(ledgerId ?? '', periodId ?? ''),
    select: (d): TrialBalanceRow[] => itemsOf(d),
    enabled: ready,
  });

  const exp = useMutation({
    mutationFn: async (fmt: Fmt) => {
      const blob = await glApi.trialBalanceFile(ledgerId ?? '', periodId ?? '', fmt);
      const p = periods.data?.find((x) => periodIdOf(x) === periodId)?.name ?? 'period';
      saveBlob(blob, `trial-balance-${p}.${fmt}`);
    },
    onError: (e) => message.error(errorMessage(e)),
  });

  const set = (k: string, v: string | undefined) => {
    const n = new URLSearchParams(sp);
    if (v) n.set(k, v);
    else n.delete(k);
    if (k === 'ledger_id') n.delete('period_id');
    setSp(n, { replace: true });
  };

  const rows = q.data ?? [];
  const sum = (k: keyof TrialBalanceRow) => round2(rows.reduce((s, r) => s + (Number(r[k]) || 0), 0));
  const money = (v: number) => formatMoney(v);
  const columns: ColumnsType<TrialBalanceRow> = [
    { title: 'Account', dataIndex: 'account' },
    { title: 'Type', dataIndex: 'account_type' },
    { title: 'Currency', dataIndex: 'currency_code' },
    { title: 'Opening', dataIndex: 'begin_balance', align: 'right', render: money },
    { title: 'Debit', dataIndex: 'period_dr', align: 'right', render: money },
    { title: 'Credit', dataIndex: 'period_cr', align: 'right', render: money },
    { title: 'Closing', dataIndex: 'end_balance', align: 'right', render: money },
  ];

  return (
    <>
      <PageHeader
        title="Trial balance"
        extra={(['csv', 'xlsx', 'pdf'] as Fmt[]).map((f) => (
          <Button key={f} icon={<DownloadOutlined />} disabled={!ready || exp.isPending} loading={exp.isPending && exp.variables === f} onClick={() => exp.mutate(f)}>
            {f.toUpperCase()}
          </Button>
        ))}
      />
      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap>
          <Select placeholder="Ledger" style={{ width: 240 }} loading={ledgers.isLoading} value={ledgerId} onChange={(v) => set('ledger_id', v)}
            options={ledgers.data?.items.map((l) => ({ value: l.id, label: `${l.code} — ${l.name}` }))} />
          <Select placeholder="Period" style={{ width: 160 }} disabled={!ledgerId} loading={periods.isLoading && !!ledgerId} value={periodId} onChange={(v) => set('period_id', v)}
            options={periods.data?.map((p) => ({ value: periodIdOf(p), label: p.name }))} />
        </Space>
      </Card>
      {!ready ? (
        <Typography.Text type="secondary">Choose a ledger and a period.</Typography.Text>
      ) : (
        <QueryState isLoading={q.isLoading} error={q.error ?? ledgers.error} onRetry={() => void q.refetch()}>
          <Table
            rowKey={(r) => `${r.account}|${r.currency_code}`}
            size="small"
            columns={columns}
            dataSource={rows}
            pagination={false}
            summary={() => (
              <Table.Summary fixed>
                <Table.Summary.Row>
                  <Table.Summary.Cell index={0} colSpan={3}><strong>Total</strong></Table.Summary.Cell>
                  <Table.Summary.Cell index={3} align="right"><strong>{money(sum('begin_balance'))}</strong></Table.Summary.Cell>
                  <Table.Summary.Cell index={4} align="right"><strong>{money(sum('period_dr'))}</strong></Table.Summary.Cell>
                  <Table.Summary.Cell index={5} align="right"><strong>{money(sum('period_cr'))}</strong></Table.Summary.Cell>
                  <Table.Summary.Cell index={6} align="right"><strong>{money(sum('end_balance'))}</strong></Table.Summary.Cell>
                </Table.Summary.Row>
              </Table.Summary>
            )}
          />
        </QueryState>
      )}
    </>
  );
}
