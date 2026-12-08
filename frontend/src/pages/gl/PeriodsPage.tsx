import { App, Button, Card, Select, Space, Table, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { errorMessage } from '../../api/client';
import { glApi, periodIdOf } from '../../api/gl';
import type { LedgerPeriod } from '../../api/gl';
import { PageHeader } from '../../components/PageHeader';
import { QueryState } from '../../components/QueryState';
import { StatusTag } from '../../components/StatusTag';
import { useLedgers, usePeriods } from './hooks';

export default function PeriodsPage() {
  const qc = useQueryClient();
  const { message, modal } = App.useApp();
  const [sp, setSp] = useSearchParams();
  const ledgers = useLedgers();
  const ledgerId = sp.get('ledger_id') ?? ledgers.data?.items[0]?.id;
  const periods = usePeriods(ledgerId);

  const change = useMutation({
    mutationFn: ({ p, open }: { p: LedgerPeriod; open: boolean }) =>
      open ? glApi.openPeriod(ledgerId ?? '', periodIdOf(p)) : glApi.closePeriod(ledgerId ?? '', periodIdOf(p)),
    onSuccess: (_, { p, open }) => {
      message.success(`${p.name} ${open ? 'opened' : 'closed'}`);
      void qc.invalidateQueries({ queryKey: ['gl', 'periods', ledgerId] });
    },
    onError: (e) => message.error(errorMessage(e)),
  });

  const columns: ColumnsType<LedgerPeriod> = [
    { title: 'Period', dataIndex: 'name' },
    { title: 'Year', dataIndex: 'fiscal_year' },
    { title: '#', dataIndex: 'period_num' },
    { title: 'Start', dataIndex: 'start_date' },
    { title: 'End', dataIndex: 'end_date' },
    { title: 'Adjusting', dataIndex: 'is_adjusting', render: (v: boolean) => (v ? 'Yes' : '') },
    { title: 'Status', dataIndex: 'status', render: (s: string) => <StatusTag status={s} /> },
    {
      title: '',
      key: 'a',
      render: (_, p) => {
        const pending = change.isPending && change.variables?.p === p;
        if (p.status === 'OPEN') {
          return (
            <Button size="small" loading={pending} disabled={change.isPending}
              onClick={() => modal.confirm({ title: `Close ${p.name}?`, content: 'No further journals can be posted to a closed period.', onOk: () => change.mutateAsync({ p, open: false }) })}>
              Close
            </Button>
          );
        }
        if (p.status !== 'PERMANENTLY_CLOSED') {
          return <Button size="small" type="primary" loading={pending} disabled={change.isPending} onClick={() => change.mutate({ p, open: true })}>Open</Button>;
        }
        return null;
      },
    },
  ];

  return (
    <>
      <PageHeader title="Accounting periods" />
      <Card size="small" style={{ marginBottom: 16 }}>
        <Space>
          <Typography.Text>Ledger</Typography.Text>
          <Select style={{ width: 260 }} loading={ledgers.isLoading} value={ledgerId}
            onChange={(v: string) => setSp({ ledger_id: v }, { replace: true })}
            options={ledgers.data?.items.map((l) => ({ value: l.id, label: `${l.code} — ${l.name}` }))} />
        </Space>
      </Card>
      <QueryState isLoading={ledgers.isLoading || (periods.isLoading && !!ledgerId)} error={ledgers.error ?? periods.error} onRetry={() => void periods.refetch()}>
        <Table rowKey={(p) => periodIdOf(p)} size="small" columns={columns} dataSource={periods.data} pagination={false} />
      </QueryState>
    </>
  );
}
